import { createPath, type Path } from "react-router-dom";

export function getRouterBasename(pathname: string): string | undefined {
  return /^\/console(?:\/|$)/.test(pathname) ? "/console" : undefined;
}

// React Router adds its basename to absolute routes. Older login URLs already
// contain /console in their redirect parameter, so normalize those here too.
export function getAuthReturnPath(redirect: string | null): string {
  if (!redirect?.startsWith("/") || redirect.startsWith("//")) return "/";
  const base = "https://console.invalid";
  try {
    const url = new URL(redirect, base);
    if (url.origin !== base) return "/";
    const pathname =
      url.pathname.replace(/^(?:\/console(?=\/|$))+/, "") || "/";
    if (/^\/(?:\/|%2f|%5c)/i.test(pathname) || /^\/login\/*$/i.test(pathname))
      return "/";
    return createPath({ pathname, search: url.search, hash: url.hash });
  } catch {
    return "/";
  }
}

export function getLoginRoute(location: Path): string {
  const redirect = getAuthReturnPath(createPath(location));
  return "/login?" + new URLSearchParams({ redirect }).toString();
}

export function getLoginHref(location: Path): string | null {
  const base = getRouterBasename(location.pathname) ?? "";
  if (/^\/login\/*$/i.test(location.pathname.slice(base.length))) return null;
  return base + getLoginRoute(location);
}
