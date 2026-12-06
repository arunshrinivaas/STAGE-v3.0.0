import { api } from "@/services/api";

export const CANONICAL_GMAIL_CALLBACK_PATH = "/auth/gmail/callback";
export const GMAIL_RETURN_STORAGE_KEY = "stage_gmail_oauth_return_to";
export const DEFAULT_GMAIL_RETURN_PATH = "/dashboard/audience";

const SENSITIVE_OAUTH_PARAMS = new Set([
  "code",
  "state",
  "scope",
  "authuser",
  "prompt",
  "hd",
  "error",
  "error_description",
]);

/**
 * Construct the single canonical Gmail OAuth redirect URI from the active browser origin
 * (works identically on http://localhost:3000 and http://127.0.0.1:3000).
 */
export function getCanonicalGmailRedirectUri(origin?: string): string {
  const baseOrigin = (
    origin ?? (typeof window !== "undefined" ? window.location.origin : "")
  )
    .trim()
    .replace(/\/+$/, "");
  if (!baseOrigin) {
    throw new Error("Unable to determine browser origin for Gmail OAuth redirect URI.");
  }
  return `${baseOrigin}${CANONICAL_GMAIL_CALLBACK_PATH}`;
}

/**
 * Validate and normalize an internal relative return destination.
 * Rejects absolute external URLs, protocol-relative URLs, backslashes, and callback self-loops.
 */
export function sanitizeInternalReturnPath(
  candidate: string | null | undefined,
  fallback: string = DEFAULT_GMAIL_RETURN_PATH
): string {
  const raw = (candidate ?? "").trim();
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return fallback;
  }
  if (/[\r\n\t]/.test(raw)) {
    return fallback;
  }
  try {
    const parsed = new URL(raw, "http://stage.local");
    if (parsed.origin !== "http://stage.local") {
      return fallback;
    }
    if (parsed.pathname === CANONICAL_GMAIL_CALLBACK_PATH) {
      return fallback;
    }
    const cleanParams = new URLSearchParams();
    parsed.searchParams.forEach((val, key) => {
      if (!SENSITIVE_OAUTH_PARAMS.has(key.toLowerCase())) {
        cleanParams.append(key, val);
      }
    });
    const qs = cleanParams.toString();
    return `${parsed.pathname}${qs ? `?${qs}` : ""}${parsed.hash || ""}`;
  } catch {
    return fallback;
  }
}

/**
 * Persist only the sanitized originating internal route in sessionStorage before OAuth redirect.
 * Never stores authorization codes, tokens, secrets, or OAuth state.
 */
export function saveGmailOAuthReturnPath(explicitPath?: string): string {
  const raw =
    explicitPath ??
    (typeof window !== "undefined"
      ? `${window.location.pathname}${window.location.search}`
      : DEFAULT_GMAIL_RETURN_PATH);
  const safePath = sanitizeInternalReturnPath(raw);
  if (typeof window !== "undefined" && window.sessionStorage) {
    window.sessionStorage.setItem(GMAIL_RETURN_STORAGE_KEY, safePath);
  }
  return safePath;
}

/**
 * Read and clear the stored originating route, returning a validated internal path.
 */
export function consumeGmailOAuthReturnPath(): string {
  if (typeof window === "undefined" || !window.sessionStorage) {
    return DEFAULT_GMAIL_RETURN_PATH;
  }
  const stored = window.sessionStorage.getItem(GMAIL_RETURN_STORAGE_KEY);
  window.sessionStorage.removeItem(GMAIL_RETURN_STORAGE_KEY);
  return sanitizeInternalReturnPath(stored);
}

/**
 * Shared Gmail OAuth initiation helper used by every STAGE entry point.
 */
export async function initiateGmailOAuth(options?: {
  returnPath?: string;
  redirectFn?: (url: string) => void;
}): Promise<{ authorization_url: string; redirectUri: string; returnPath: string }> {
  const returnPath = saveGmailOAuthReturnPath(options?.returnPath);
  const redirectUri = getCanonicalGmailRedirectUri();
  const res = await api.startGmailOAuth(redirectUri);
  const navigate =
    options?.redirectFn ?? ((url: string) => window.location.assign(url));
  navigate(res.authorization_url);
  return { authorization_url: res.authorization_url, redirectUri, returnPath };
}
