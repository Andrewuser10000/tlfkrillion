import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ChangePasswordPage } from "./ChangePasswordPage";
import { AuthContext } from "../app/auth";
import { postJson } from "../shared/api";

vi.mock("../shared/api", () => ({ postJson: vi.fn() }));

function renderPage(username = "reef-diver") {
  return render(
    <AuthContext.Provider value={{ user: { id: 2, username, is_admin: false, created_at: "", updated_at: "" }, loading: false, login: vi.fn(), register: vi.fn(), logout: vi.fn() }}>
      <MemoryRouter initialEntries={["/change-password"]}><Routes><Route path="/change-password" element={<ChangePasswordPage />} /><Route path="/profile" element={<p>Profile page</p>} /><Route path="/" element={<p>Home page</p>} /></Routes></MemoryRouter>
    </AuthContext.Provider>,
  );
}

describe("ChangePasswordPage", () => {
  beforeEach(() => vi.clearAllMocks());
  it("submits the current and new password", async () => {
    vi.mocked(postJson).mockResolvedValue({ password_changed: true });
    renderPage();
    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "old-password" } });
    fireEvent.change(screen.getByLabelText("New password"), { target: { value: "new-password" } });
    fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: "new-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    await waitFor(() => expect(postJson).toHaveBeenCalledWith("/auth/change-password", { current_password: "old-password", new_password: "new-password" }));
    expect(await screen.findByText("Profile page")).toBeTruthy();
  });
  it("does not show the form for the shared user account", () => {
    renderPage("user");
    expect(screen.queryByText("Change Player Password")).toBeNull();
    expect(screen.getByText("Home page")).toBeTruthy();
  });
});
