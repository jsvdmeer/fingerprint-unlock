/*
 * pam_fingerprint_unlock: authenticate with a fingerprint OR a password,
 * whichever comes first.
 *
 * The password prompt is shown straight away ("Password or fingerprint:") and
 * fprintd verifies the finger at the same time, without a time limit. When the
 * finger matches, the module succeeds and the pending password prompt is
 * cancelled. When a password is typed, it is handed to the next module
 * (pam_unix with try_first_pass) through PAM_AUTHTOK and this module returns
 * PAM_AUTHINFO_UNAVAIL. An empty password just falls through to the normal
 * password prompt.
 *
 * It does nothing (PAM_AUTHINFO_UNAVAIL, no prompt) for remote sessions, when
 * there is no sensor, no enrolled finger, or the sensor is in use.
 *
 * Options: debug, max-tries=N (non-matching touches before the fingerprint
 * stops listening, default 5), timeout=N (seconds, 0 = no limit, default 0).
 *
 * This program is free software; you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the Free
 * Software Foundation; either version 2 of the License, or (at your option)
 * any later version.
 */

#define _GNU_SOURCE
#include <errno.h>
#include <stdarg.h>
#include <fcntl.h>
#include <libintl.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syslog.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include <security/pam_ext.h>
#include <security/pam_modules.h>
#include <systemd/sd-bus.h>
#include <systemd/sd-login.h>

#define FP_NAME "net.reactivated.Fprint"
#define FP_MANAGER "/net/reactivated/Fprint/Manager"
#define FP_DEVICE FP_NAME ".Device"
#define DOMAIN "fingerprint-unlock"
#ifndef LOCALEDIR
#define LOCALEDIR "/usr/share/locale"
#endif
#define CALL_TIMEOUT_USEC (10 * 1000 * 1000ULL)

#define _(s) dgettext (DOMAIN, s)

struct ctx
{
  pam_handle_t *pamh;
  sd_bus       *bus;
  char         *device;
  bool          debug;
  int           max_tries;
  int           timeout_sec;

  /* fingerprint state, main thread only */
  bool          listening;
  bool          matched;
  bool          verify_done;
  bool          fprintd_gone;
  int           tries;

  /* password thread */
  pthread_t     thread;
  bool          thread_started;
  int           wake[2];
  char         *password;       /* written by the thread before waking */
  int           conv_ret;
};

#define D(c, ...) do { if ((c)->debug) pam_syslog ((c)->pamh, LOG_DEBUG, __VA_ARGS__); } while (0)

static void
parse_args (struct ctx *c, int argc, const char **argv)
{
  c->max_tries = 5;
  c->timeout_sec = 0;
  for (int i = 0; i < argc; i++)
    {
      if (strcmp (argv[i], "debug") == 0)
        c->debug = true;
      else if (strncmp (argv[i], "max-tries=", 10) == 0)
        c->max_tries = atoi (argv[i] + 10) > 0 ? atoi (argv[i] + 10) : 5;
      else if (strncmp (argv[i], "timeout=", 8) == 0)
        c->timeout_sec = atoi (argv[i] + 8) > 0 ? atoi (argv[i] + 8) : 0;
      else
        pam_syslog (c->pamh, LOG_WARNING, "unknown option: %s", argv[i]);
    }
}

static bool
is_remote (pam_handle_t *pamh)
{
  const void *rhost = NULL;
  char *session = NULL;
  bool remote = false;

  if (pam_get_item (pamh, PAM_RHOST, &rhost) == PAM_SUCCESS && rhost &&
      *(const char *) rhost && strcmp (rhost, "localhost") != 0)
    return true;

  if (sd_pid_get_session (0, &session) >= 0 && session)
    {
      remote = sd_session_is_remote (session) > 0;
      free (session);
    }
  return remote;
}

/* -- fprintd ------------------------------------------------------------ */

static int
call (struct ctx *c, const char *method, sd_bus_message **reply, const char *types, ...)
{
  sd_bus_error error = SD_BUS_ERROR_NULL;
  sd_bus_message *m = NULL;
  va_list ap;
  int r;

  r = sd_bus_message_new_method_call (c->bus, &m, FP_NAME, c->device, FP_DEVICE, method);
  if (r >= 0 && types)
    {
      va_start (ap, types);
      r = sd_bus_message_appendv (m, types, ap);
      va_end (ap);
    }
  if (r >= 0)
    r = sd_bus_call (c->bus, m, CALL_TIMEOUT_USEC, &error, reply);
  if (r < 0)
    D (c, "%s failed: %s", method, error.message ? error.message : strerror (-r));
  sd_bus_error_free (&error);
  sd_bus_message_unref (m);
  return r;
}

static int
on_verify_status (sd_bus_message *m, void *data, sd_bus_error *ret_error)
{
  struct ctx *c = data;
  const char *result = NULL;
  int done = 0;

  (void) ret_error;
  if (sd_bus_message_read (m, "sb", &result, &done) < 0 || !c->listening)
    return 0;
  D (c, "verify result: %s%s", result, done ? " (done)" : "");
  if (strcmp (result, "verify-match") == 0)
    c->matched = true;
  if (done)
    c->verify_done = true;
  return 0;
}

static int
on_owner_changed (sd_bus_message *m, void *data, sd_bus_error *ret_error)
{
  struct ctx *c = data;
  const char *name, *old_owner, *new_owner;

  (void) ret_error;
  if (sd_bus_message_read (m, "sss", &name, &old_owner, &new_owner) >= 0 &&
      strcmp (name, FP_NAME) == 0 && *old_owner)
    {
      D (c, "fprintd went away");
      c->fprintd_gone = true;
    }
  return 0;
}

/* Find the device, check there is an enrolled finger, claim and start. */
static bool
start_fingerprint (struct ctx *c, const char *user)
{
  sd_bus_error error = SD_BUS_ERROR_NULL;
  sd_bus_message *reply = NULL;
  const char *path;
  int r, n = 0;

  if (sd_bus_open_system (&c->bus) < 0)
    return false;

  r = sd_bus_call_method (c->bus, FP_NAME, FP_MANAGER, FP_NAME ".Manager", "GetDefaultDevice",
                          &error, &reply, NULL);
  if (r < 0 || sd_bus_message_read (reply, "o", &path) < 0)
    {
      D (c, "no fingerprint device: %s", error.message ? error.message : strerror (-r));
      sd_bus_error_free (&error);
      sd_bus_message_unref (reply);
      return false;
    }
  c->device = strdup (path);
  reply = sd_bus_message_unref (reply);

  if (call (c, "ListEnrolledFingers", &reply, "s", user) < 0)
    return false;   /* also: net.reactivated.Fprint.Error.NoEnrolledPrints */
  if (sd_bus_message_enter_container (reply, 'a', "s") >= 0)
    {
      const char *finger;
      while (sd_bus_message_read (reply, "s", &finger) > 0)
        n++;
    }
  reply = sd_bus_message_unref (reply);
  if (n == 0)
    return false;

  sd_bus_match_signal (c->bus, NULL, FP_NAME, c->device, FP_DEVICE, "VerifyStatus",
                       on_verify_status, c);
  sd_bus_match_signal (c->bus, NULL, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                       "org.freedesktop.DBus", "NameOwnerChanged", on_owner_changed, c);

  if (call (c, "Claim", NULL, "s", user) < 0)
    return false;   /* e.g. in use by someone else: plain password */
  if (call (c, "VerifyStart", NULL, "s", "any") < 0)
    {
      call (c, "Release", NULL, NULL);
      return false;
    }
  c->listening = true;
  return true;
}

static void
stop_fingerprint (struct ctx *c)
{
  if (!c->bus || c->fprintd_gone)
    return;
  if (c->listening)
    call (c, "VerifyStop", NULL, NULL);
  c->listening = false;
  call (c, "Release", NULL, NULL);
}

/* -- password thread ----------------------------------------------------- */

static void *
password_thread (void *data)
{
  struct ctx *c = data;
  char *resp = NULL;

  pthread_setcanceltype (PTHREAD_CANCEL_DEFERRED, NULL);
  c->conv_ret = pam_prompt (c->pamh, PAM_PROMPT_ECHO_OFF, &resp, "%s",
                            _("Password or fingerprint: "));
  c->password = resp;
  if (write (c->wake[1], "x", 1) < 0)
    { /* the main thread also notices the thread ending via pthread_join */ }
  return NULL;
}

static uint64_t
now_usec (void)
{
  struct timespec ts;

  clock_gettime (CLOCK_MONOTONIC, &ts);
  return (uint64_t) ts.tv_sec * 1000000ULL + ts.tv_nsec / 1000;
}

/* Wait until: finger matched, password entered, or the time limit. */
static void
wait_loop (struct ctx *c)
{
  const uint64_t deadline = c->timeout_sec ? now_usec () + c->timeout_sec * 1000000ULL : 0;

  for (;;)
    {
      struct pollfd fds[2];
      uint64_t bus_timeout = UINT64_MAX;
      int ms = -1, nfds = 1, r;

      while ((r = sd_bus_process (c->bus, NULL)) > 0)
        ;
      if (r < 0)
        c->fprintd_gone = true;

      if (c->matched)
        return;
      if (c->fprintd_gone)
        c->listening = false;
      if (c->listening && c->verify_done)
        {
          /* A non-matching touch (or an error): try again a few times. */
          c->verify_done = false;
          call (c, "VerifyStop", NULL, NULL);
          if (++c->tries < c->max_tries && call (c, "VerifyStart", NULL, "s", "any") >= 0)
            D (c, "listening again (%d/%d)", c->tries, c->max_tries);
          else
            {
              D (c, "fingerprint stopped listening; waiting for the password");
              c->listening = false;
              call (c, "Release", NULL, NULL);
            }
        }

      fds[0].fd = c->wake[0];
      fds[0].events = POLLIN;
      if (c->listening)
        {
          fds[1].fd = sd_bus_get_fd (c->bus);
          fds[1].events = sd_bus_get_events (c->bus);
          nfds = 2;
          if (sd_bus_get_timeout (c->bus, &bus_timeout) >= 0 && bus_timeout != UINT64_MAX)
            {
              uint64_t now = now_usec ();
              ms = bus_timeout > now ? (int) ((bus_timeout - now + 999) / 1000) : 0;
            }
        }
      if (deadline)
        {
          uint64_t now = now_usec ();
          int left = deadline > now ? (int) ((deadline - now + 999) / 1000) : 0;
          if (left == 0 && c->listening)
            {
              D (c, "time limit reached");
              call (c, "VerifyStop", NULL, NULL);
              call (c, "Release", NULL, NULL);
              c->listening = false;
            }
          else if (c->listening)
            ms = ms < 0 ? left : (ms < left ? ms : left);
        }

      r = poll (fds, nfds, ms);
      if (r < 0 && errno != EINTR)
        return;
      if (fds[0].revents & (POLLIN | POLLHUP))
        return;   /* the password thread finished */
    }
}

/* -- entry points ------------------------------------------------------- */

PAM_EXTERN int
pam_sm_authenticate (pam_handle_t *pamh, int flags, int argc, const char **argv)
{
  struct ctx c = { .pamh = pamh, .wake = { -1, -1 } };
  const char *user = NULL;
  struct termios saved_tty;
  bool have_tty = false;
  int tty = -1, ret = PAM_AUTHINFO_UNAVAIL;

  (void) flags;
  parse_args (&c, argc, argv);
  bindtextdomain (DOMAIN, LOCALEDIR);
  bind_textdomain_codeset (DOMAIN, "UTF-8");

  if (pam_get_user (pamh, &user, NULL) != PAM_SUCCESS || !user || !*user)
    return PAM_AUTHINFO_UNAVAIL;
  if (is_remote (pamh))
    {
      D (&c, "remote session, not using the fingerprint");
      return PAM_AUTHINFO_UNAVAIL;
    }
  if (!start_fingerprint (&c, user))
    goto out;

  /* The terminal state, to restore it if a terminal prompt gets cancelled. */
  tty = open ("/dev/tty", O_RDWR | O_NOCTTY | O_CLOEXEC);
  if (tty >= 0 && tcgetattr (tty, &saved_tty) == 0)
    have_tty = true;

  if (pipe2 (c.wake, O_CLOEXEC) < 0 ||
      pthread_create (&c.thread, NULL, password_thread, &c) != 0)
    {
      stop_fingerprint (&c);
      goto out;
    }
  c.thread_started = true;

  wait_loop (&c);

  if (c.matched)
    {
      /* The prompt is still waiting for input: cancel it. */
      pthread_cancel (c.thread);
      pthread_join (c.thread, NULL);
      if (have_tty)
        {
          tcsetattr (tty, TCSANOW, &saved_tty);
          if (write (tty, "\n", 1) < 0)
            { /* cosmetic only */ }
        }
      stop_fingerprint (&c);
      pam_syslog (pamh, LOG_INFO, "fingerprint accepted for %s", user);
      ret = PAM_SUCCESS;
      goto out;
    }

  pthread_join (c.thread, NULL);
  stop_fingerprint (&c);
  if (c.conv_ret == PAM_SUCCESS && c.password && *c.password)
    {
      /* Hand the password to pam_unix (try_first_pass). */
      pam_set_item (pamh, PAM_AUTHTOK, c.password);
      D (&c, "password entered, passing it on");
    }
  else
    D (&c, "no password entered, falling back to the normal prompt");
  ret = PAM_AUTHINFO_UNAVAIL;

out:
  if (c.password)
    {
      explicit_bzero (c.password, strlen (c.password));
      free (c.password);
    }
  if (c.wake[0] >= 0)
    close (c.wake[0]);
  if (c.wake[1] >= 0)
    close (c.wake[1]);
  if (tty >= 0)
    close (tty);
  free (c.device);
  if (c.bus)
    sd_bus_flush_close_unref (c.bus);
  return ret;
}

PAM_EXTERN int
pam_sm_setcred (pam_handle_t *pamh, int flags, int argc, const char **argv)
{
  (void) pamh;
  (void) flags;
  (void) argc;
  (void) argv;
  return PAM_SUCCESS;
}
