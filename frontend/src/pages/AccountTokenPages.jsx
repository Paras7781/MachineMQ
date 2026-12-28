import React, { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CheckCircle2, KeyRound, Loader2, Mail, ShieldCheck } from "lucide-react";
import { apiFetch } from "../services/api";

function AuthCardShell({ title, subtitle, children }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-navy-950 via-navy-900 to-slate-900 p-4">
      <div className="w-full max-w-md rounded-xl border border-slate-700/60 bg-white p-7 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-5 flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-lg bg-navy-900 text-lg font-extrabold text-white shadow">
            M
          </div>
          <div>
            <h1 className="text-lg font-bold tracking-tight text-navy-950 dark:text-white">{title}</h1>
            <p className="text-xs text-slate-500">{subtitle}</p>
          </div>
        </div>
        {children}
        <div className="mt-5 flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600 dark:border-slate-800 dark:bg-slate-800/60 dark:text-slate-400">
          <ShieldCheck className="h-4 w-4 shrink-0 text-navy-700 dark:text-blue-400" />
          <span>Passwords are encrypted with Argon2id and never visible to platform owners or administrators.</span>
        </div>
      </div>
    </div>
  );
}

export function ActivateAccountPage() {
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState(null);
  const [done, setDone] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErr(null);
    if (newPassword !== confirmPassword) {
      setErr("Passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await apiFetch("/auth/activate", {
        method: "POST",
        body: JSON.stringify({ token, new_password: newPassword, confirm_password: confirmPassword }),
      });
      setDone(res);
    } catch (error) {
      setErr(error?.message || "Activation failed. The link may be expired or already used.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthCardShell title="Activate Your Account" subtitle="Set your private password to access your MachinaIQ workspace.">
      {!token ? (
        <div className="space-y-3 text-xs">
          <div className="rounded border border-red-300 bg-red-50 p-3 text-red-800">
            Missing activation token. Open the complete activation link sent to your registered email address.
          </div>
          <Link to="/" className="inline-block font-semibold text-navy-800 hover:underline">Back to Sign In</Link>
        </div>
      ) : done ? (
        <div className="space-y-4 text-xs">
          <div className="flex items-start gap-2 rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-emerald-900">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <div className="font-bold">Account Activated</div>
              <p className="mt-0.5">Username <strong>{done.username}</strong> is ready. {done.message}</p>
            </div>
          </div>
          <Link to="/" className="flex w-full items-center justify-center rounded-lg bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700">
            Continue to Sign In
          </Link>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          {err && <div className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">{err}</div>}
          <div>
            <label htmlFor="act-password" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Create Password (min 8 chars, letters &amp; numbers)
            </label>
            <input id="act-password" type="password" required minLength={8} value={newPassword} onChange={(e) => setNewPassword(e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm dark:border-slate-700 dark:bg-slate-800 dark:text-white" />
          </div>
          <div>
            <label htmlFor="act-confirm" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Confirm Password
            </label>
            <input id="act-confirm" type="password" required minLength={8} value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm dark:border-slate-700 dark:bg-slate-800 dark:text-white" />
          </div>
          <button type="submit" disabled={submitting} className="flex w-full items-center justify-center gap-2 rounded-lg bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700 disabled:opacity-60">
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <KeyRound className="h-4 w-4" />}
            Activate Account
          </button>
          <div className="text-center text-xs">
            <Link to="/" className="font-medium text-slate-600 hover:text-navy-800 hover:underline">Back to Sign In</Link>
          </div>
        </form>
      )}
    </AuthCardShell>
  );
}

export function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState(null);
  const [resp, setResp] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErr(null);
    setSubmitting(true);
    try {
      const res = await apiFetch("/auth/forgot-password", {
        method: "POST",
        body: JSON.stringify({ email: email.trim() }),
      });
      setResp(res);
    } catch (error) {
      setErr(error?.message || "Could not submit recovery request.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthCardShell title="Reset Your Password" subtitle="Enter your registered email to receive a single-use recovery link.">
      {resp ? (
        <div className="space-y-4 text-xs">
          <div className={`rounded-lg border p-3 ${resp.email_delivery_configured ? "border-emerald-300 bg-emerald-50 text-emerald-900" : "border-amber-300 bg-amber-50 text-amber-900"}`}>
            {resp.message}
          </div>
          <Link to="/" className="flex w-full items-center justify-center rounded-lg bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700">
            Return to Sign In
          </Link>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          {err && <div className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">{err}</div>}
          <div>
            <label htmlFor="fp-email" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Registered Email Address
            </label>
            <input id="fp-email" type="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm dark:border-slate-700 dark:bg-slate-800 dark:text-white" />
          </div>
          <button type="submit" disabled={submitting} className="flex w-full items-center justify-center gap-2 rounded-lg bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700 disabled:opacity-60">
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Mail className="h-4 w-4" />}
            Send Recovery Link
          </button>
          <div className="text-center text-xs">
            <Link to="/" className="font-medium text-slate-600 hover:text-navy-800 hover:underline">Back to Sign In</Link>
          </div>
        </form>
      )}
    </AuthCardShell>
  );
}

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState(null);
  const [done, setDone] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErr(null);
    if (newPassword !== confirmPassword) {
      setErr("Passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await apiFetch("/auth/reset-password", {
        method: "POST",
        body: JSON.stringify({ token, new_password: newPassword, confirm_password: confirmPassword }),
      });
      setDone(res);
    } catch (error) {
      setErr(error?.message || "Password reset failed. The link may be expired or already used.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthCardShell title="Choose a New Password" subtitle="All existing sessions will be signed out after reset.">
      {!token ? (
        <div className="space-y-3 text-xs">
          <div className="rounded border border-red-300 bg-red-50 p-3 text-red-800">
            Missing recovery token. Request a new password reset link.
          </div>
          <Link to="/forgot-password" className="inline-block font-semibold text-navy-800 hover:underline">Request Reset Link</Link>
        </div>
      ) : done ? (
        <div className="space-y-4 text-xs">
          <div className="flex items-start gap-2 rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-emerald-900">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            <div>{done.message}</div>
          </div>
          <Link to="/" className="flex w-full items-center justify-center rounded-lg bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700">
            Sign In with New Password
          </Link>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          {err && <div className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">{err}</div>}
          <div>
            <label htmlFor="rp-password" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              New Password (min 8 chars, letters &amp; numbers)
            </label>
            <input id="rp-password" type="password" required minLength={8} value={newPassword} onChange={(e) => setNewPassword(e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm dark:border-slate-700 dark:bg-slate-800 dark:text-white" />
          </div>
          <div>
            <label htmlFor="rp-confirm" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Confirm New Password
            </label>
            <input id="rp-confirm" type="password" required minLength={8} value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm dark:border-slate-700 dark:bg-slate-800 dark:text-white" />
          </div>
          <button type="submit" disabled={submitting} className="flex w-full items-center justify-center gap-2 rounded-lg bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700 disabled:opacity-60">
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <KeyRound className="h-4 w-4" />}
            Update Password
          </button>
        </form>
      )}
    </AuthCardShell>
  );
}

export function VerifyEmailPage() {
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [state, setState] = useState({ status: "loading", message: "Verifying your new email address..." });

  useEffect(() => {
    if (!token) {
      setState({ status: "error", message: "Missing email verification token." });
      return;
    }
    apiFetch("/auth/verify-email", {
      method: "POST",
      body: JSON.stringify({ token }),
    })
      .then((res) => setState({ status: "ok", message: `Email address updated and verified: ${res.email}` }))
      .catch((err) => setState({ status: "error", message: err?.message || "Verification link invalid or expired." }));
  }, [token]);

  return (
    <AuthCardShell title="Email Verification" subtitle="Confirming your updated MachinaIQ email address.">
      <div className="space-y-4 text-xs">
        <div className={`rounded-lg border p-3 ${state.status === "ok" ? "border-emerald-300 bg-emerald-50 text-emerald-900" : state.status === "error" ? "border-red-300 bg-red-50 text-red-800" : "border-slate-200 bg-slate-50 text-slate-700"}`}>
          {state.message}
        </div>
        <Link to="/" className="flex w-full items-center justify-center rounded-lg bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700">
          Return to MachinaIQ
        </Link>
      </div>
    </AuthCardShell>
  );
}
