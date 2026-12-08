import { describe, expect, it } from "vitest";
import { getAuthReturnPath, getLoginHref, getLoginRoute } from "./authNavigation";

describe("authentication navigation", () => {
  it.each([
    ["/chat/a?agent=taiyi&x=%2B#log", "/chat/a?agent=taiyi&x=%2B#log"],
    ["/console/chat/a?x=1#log", "/chat/a?x=1#log"],
    ["/console/console/chat?x=1#log", "/chat?x=1#log"],
    ["/console?agent=taiyi#time", "/?agent=taiyi#time"],
    ["/consoles", "/consoles"],
    ["/chat/%E5%A4%A9%E6%9E%A2?x=%26&x=%23#data", "/chat/%E5%A4%A9%E6%9E%A2?x=%26&x=%23#data"],
    ["/chat?source=https://example.org", "/chat?source=https://example.org"],
    [null, "/"],
    ["//example.org/path", "/"],
    ["https://example.org/path", "/"],
    ["/\\example.org/path", "/"],
    ["/console//example.org", "/"],
    ["/console/%2Fexample.org", "/"],
    ["/console/login/?redirect=/login", "/"],
  ])("returns a router-local destination for %s", (value, expected) => {
    expect(getAuthReturnPath(value)).toBe(expected);
  });

  it.each(["/chat", "/console/chat"])("preserves %s and its parameters through both login entry points", (pathname) => {
    const location = { pathname, search: "?name=sample%20data&flag=1", hash: "#state" };
    const login = new URL(getLoginHref(location)!, "http://localhost");
    const routerLogin = new URL(getLoginRoute(location), "http://localhost");
    expect(routerLogin.pathname).toBe("/login");
    expect(login.pathname).toBe(pathname.replace("chat", "login"));
    const destination = "/chat?name=sample%20data&flag=1#state";
    expect(getAuthReturnPath(routerLogin.searchParams.get("redirect"))).toBe(destination);
    expect(getAuthReturnPath(login.searchParams.get("redirect"))).toBe(destination);
  });
});
