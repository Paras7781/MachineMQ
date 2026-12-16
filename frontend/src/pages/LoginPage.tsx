import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Lock, Shield, UserCheck } from "lucide-react";
import { useAuth } from "../hooks/useAuth";

const loginSchema = z.object({
  username_or_employee_id: z.string().min(1, "Enter username or employee ID"),
  password: z.string().min(1, "Enter password"),
});

type LoginForm = z.infer<typeof loginSchema>;

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginForm>({ resolver: zodResolver(loginSchema) });

  const onSubmit = async (data: LoginForm) => {
    setErrorMsg(null);
    try {
      await login(data.username_or_employee_id, data.password);
      navigate("/");
    } catch (err: any) {
      setErrorMsg(err?.message || "Login failed");
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-navy-950 p-4">
      <div className="w-full max-w-md rounded-lg border border-navy-800 bg-white p-7 shadow-2xl dark:bg-slate-900">
        <div className="mb-6 flex items-center gap-3 border-b border-slate-200 pb-4 dark:border-slate-700">
          <div className="flex h-10 w-10 items-center justify-center rounded-md bg-navy-800 text-lg font-bold text-white">
            M
          </div>
          <div>
            <h1 className="text-xl font-bold text-navy-950 dark:text-white">MachinaIQ</h1>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Machine Shop Capacity Planning & Production Scheduling
            </p>
          </div>
        </div>

        {errorMsg && (
          <div className="mb-4 rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-800 dark:bg-red-950/60 dark:text-red-300">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
          <div>
            <label htmlFor="username_or_employee_id" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Username or Employee ID
            </label>
            <div className="relative">
              <UserCheck className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
              <input
                id="username_or_employee_id"
                type="text"
                autoComplete="username"
                {...register("username_or_employee_id")}
                placeholder="e.g., admin or EMP-001"
                className="w-full rounded border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm focus:border-navy-700 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
            {errors.username_or_employee_id && (
              <p className="mt-1 text-xs text-red-600">{errors.username_or_employee_id.message}</p>
            )}
          </div>

          <div>
            <label htmlFor="password" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Password
            </label>
            <div className="relative">
              <Lock className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
              <input
                id="password"
                type="password"
                autoComplete="current-password"
                {...register("password")}
                placeholder="Enter password"
                className="w-full rounded border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm focus:border-navy-700 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
            {errors.password && <p className="mt-1 text-xs text-red-600">{errors.password.message}</p>}
          </div>

          <button
            type="submit"
            disabled={isSubmitting}
            className="w-full rounded bg-navy-800 py-2.5 text-sm font-semibold text-white hover:bg-navy-700 disabled:opacity-60"
          >
            {isSubmitting ? "Signing in..." : "Sign In"}
          </button>
        </form>

        <div className="mt-5 flex items-center gap-2 rounded bg-slate-50 p-2.5 text-[11px] text-slate-500 dark:bg-slate-800/60 dark:text-slate-400">
          <Shield className="h-4 w-4 shrink-0 text-navy-700 dark:text-blue-400" />
          <span>On-premise authenticated session. All actions are audited.</span>
        </div>
      </div>
    </div>
  );
}

