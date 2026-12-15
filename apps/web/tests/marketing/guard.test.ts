import { describe, expect, it } from "vitest";
import { gateView } from "../../components/marketing/gate";
import { loginUrl } from "../../lib/auth/token";

describe("the session guard (app/w and app/p layouts)", () => {
  it("shows the page only to someone signed in", () => {
    expect(gateView("signed-in")).toBe("page");
    expect(gateView("loading")).toBe("wait");
    expect(gateView("signed-out")).toBe("wait");
  });

  it("offers a retry when the API cannot be reached, instead of logging the person out", () => {
    expect(gateView("error")).toBe("retry");
  });

  it("sends a signed-out person to log in, coming back to the same page and query", () => {
    expect(loginUrl("/w/ws1")).toBe("/login?next=%2Fw%2Fws1");
    expect(loginUrl("/p/abc123?sheet=A-101")).toBe("/login?next=%2Fp%2Fabc123%3Fsheet%3DA-101");
    expect(loginUrl("/w/ws1/knowledge")).toBe("/login?next=%2Fw%2Fws1%2Fknowledge");
  });

  it("never sends the person off the site", () => {
    expect(loginUrl("//evil.example/p/1")).toBe("/login");
    expect(loginUrl("https://evil.example")).toBe("/login");
  });
});
