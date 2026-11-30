import { useRef, useState } from "react";

export function useManagementDialogAction() {
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(action: () => Promise<void>, fallback: string) {
    if (pending.current) return false;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
      return true;
    } catch (reason) {
      setError(reason instanceof Error && reason.message ? reason.message : fallback);
      return false;
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return { busy, error, setError, submit };
}
