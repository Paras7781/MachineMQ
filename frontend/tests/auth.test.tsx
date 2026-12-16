import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const authApi = vi.hoisted(() => {
  let rejectMe: (reason?: unknown) => void = () => undefined;
  const pendingMe = new Promise((_resolve, reject) => {
    rejectMe = reject;
  });
  const user = {
    id: 1,
    employee_id: "EMP-01",
    username: "operator",
    full_name: "Operator",
    is_active: true,
    must_change_password: false,
    roles: ["OPERATOR"],
    permissions: ["execution:view"],
  };
  const apiFetch = vi.fn((path: string) => {
    if (path === "/auth/me") return pendingMe;
    if (path === "/auth/login") return Promise.resolve({ access_token: "test-token", user });
    return Promise.resolve({});
  });
  return {
    apiFetch,
    rejectMe: (reason?: unknown) => rejectMe(reason),
  };
});

vi.mock("../src/services/api", () => ({
  apiFetch: authApi.apiFetch,
  setAccessToken: vi.fn(),
}));

import { AuthProvider, useAuth } from "../src/hooks/useAuth";

function AuthState() {
  const { user, login } = useAuth();
  return (
    <div>
      <span data-testid="auth-user">{user?.username || "anonymous"}</span>
      <button onClick={() => void login("operator", "password")}>Login</button>
    </div>
  );
}

describe("authentication hydration", () => {
  it("does not let a stale unauthenticated hydration response overwrite a successful login", async () => {
    render(
      <AuthProvider>
        <AuthState />
      </AuthProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Login" }));
    await waitFor(() => expect(screen.getByTestId("auth-user")).toHaveTextContent("operator"));

    await act(async () => {
      authApi.rejectMe(new Error("401 from request started before login"));
      await Promise.resolve();
    });

    expect(screen.getByTestId("auth-user")).toHaveTextContent("operator");
  });
});
