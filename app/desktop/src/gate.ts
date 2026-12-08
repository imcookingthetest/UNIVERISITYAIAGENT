import type { GateInfo } from "./types";

const WHY: Record<string, string> = {
  billing_verification_required: "You have not declared yet that the Google project has no billing account.",
  no_key: "Your earlier declaration cannot be checked because no Gemini key is stored.",
  key_changed: "The stored key is not the one you declared for. A new key closes the protection until you declare again.",
  attestation_expired: "Your declaration is older than 30 days and has to be renewed.",
  gate_error: "The protection state could not be read, so it stays closed to be safe.",
};

/** The exact reason the Gemini billing protection is closed (or uncertain). Empty when it is open. */
export const gateWhy = (g: Pick<GateInfo, "open" | "reason"> | undefined | null): string => (!g || g.open ? "" : WHY[g.reason] ?? "The protection could not be confirmed open, so it stays closed.");
