/*
This page lets a signed-in player change their own password.
Edit it when the player password form changes; copy its form pattern for similar account settings.
*/

import { useActionState, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { useAuth } from "../app/auth";
import { postJson } from "../shared/api";

export function ChangePasswordPage() {
  const { user, loading } = useAuth();
  const navigate = useNavigate();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, submit, busy] = useActionState(async () => {
    if (newPassword !== confirmPassword) return "The new passwords do not match.";
    try {
      await postJson<{ password_changed: boolean }>("/auth/change-password", { current_password: currentPassword, new_password: newPassword });
      navigate("/profile", { replace: true });
      return "";
    } catch (submitError) {
      return submitError instanceof Error ? submitError.message : "Could not change your password.";
    }
  }, "");

  if (loading) return <p>Loading session...</p>;
  if (!user) return <Navigate to="/login" replace />;
  if (user.username.toLowerCase() === "user") return <Navigate to="/" replace />;

  return (
    <section className="login-panel mx-auto max-w-md rounded-3xl border border-slate-200/80 bg-white/85 p-8 shadow-lg shadow-slate-200/70">
      <h2 className="text-2xl font-semibold text-slate-900">Change Player Password</h2>
      <p className="mt-2 text-sm text-slate-600">Change the password for {user.username}. Enter your current password first.</p>
      <form className="mt-6 space-y-4" action={submit}>
        <label className="block"><span className="mb-2 block text-sm font-medium text-slate-700">Current password</span><input className="w-full rounded-2xl border border-slate-300 bg-slate-50 px-4 py-3" type="password" autoComplete="current-password" required value={currentPassword} onChange={e => setCurrentPassword(e.target.value)} /></label>
        <label className="block"><span className="mb-2 block text-sm font-medium text-slate-700">New password</span><input className="w-full rounded-2xl border border-slate-300 bg-slate-50 px-4 py-3" type="password" autoComplete="new-password" minLength={8} maxLength={128} required value={newPassword} onChange={e => setNewPassword(e.target.value)} /></label>
        <label className="block"><span className="mb-2 block text-sm font-medium text-slate-700">Confirm new password</span><input className="w-full rounded-2xl border border-slate-300 bg-slate-50 px-4 py-3" type="password" autoComplete="new-password" minLength={8} maxLength={128} required value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)} /></label>
        {error && <p role="alert" className="rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>}
        <button className="w-full rounded-2xl bg-slate-900 px-4 py-3 font-semibold text-white" disabled={busy} type="submit">{busy ? "Changing password…" : "Change password"}</button>
      </form>
    </section>
  );
}
