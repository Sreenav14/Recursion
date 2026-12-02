import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";
import { SessionProvider } from "./api/session";
import { Login } from "./screens/Login";
import { Sample } from "./screens/Sample";

/**
 * Headless render smoke (jsdom): the signed-out gate renders the login
 * screen, and the labelled sample workspace renders end to end —
 * including the string-micros budget panel — with no API present.
 */
function wrap(node: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <SessionProvider>{node}</SessionProvider>
    </QueryClientProvider>,
  );
}

describe("smoke renders", () => {
  it("login screen renders the dev-token sign-in", () => {
    wrap(<Login />);
    expect(screen.getByText(/sign in/i)).toBeTruthy();
  });

  it("sample workspace renders with string-micros budget figures", () => {
    wrap(<Sample />);
    expect(screen.getByText(/Sample workspace/)).toBeTruthy();
    expect(screen.getByText("Budget commitment")).toBeTruthy();
    expect(screen.getByText(/cap \$5\.00/)).toBeTruthy();
    expect(screen.getByText(/\$1\.84/)).toBeTruthy();
  });
});
