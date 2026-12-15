/**
 * Accounts in the browser: the session token and the hooks pages use.
 *
 * `useRequireSession()` guards pages inside the app; `useSession()` tells any
 * page who is signed in; `signOut()` ends the session. The REST and AG-UI
 * clients send the token themselves. See `./session.ts` and `./token.ts`.
 */
export { meQueryKey, signOut, useRequireSession, useSession, useSessionToken } from "./session";
export type { SessionState, SessionStatus } from "./session";
export {
  authHeader,
  clearSessionToken,
  getSessionToken,
  loginUrl,
  safeNextPath,
  setSessionToken,
  SESSION_KEY,
} from "./token";
