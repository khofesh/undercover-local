import type { ReactNode } from "react";
import type { SignedInHandler } from "./api";
import { SessionContext } from "./session";

export function SessionProvider({
  handler,
  children,
}: Readonly<{ handler: SignedInHandler; children: ReactNode }>) {
  return (
    <SessionContext.Provider value={handler}>
      {children}
    </SessionContext.Provider>
  );
}
