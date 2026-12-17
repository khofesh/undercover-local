import { createContext, useContext } from "react";
import type { SignedInHandler } from "./api";

export const SessionContext = createContext<SignedInHandler | null>(null);

export function useHandler(): SignedInHandler {
  const handler = useContext(SessionContext);
  if (!handler) throw new Error("No signed-in handler");
  return handler;
}
