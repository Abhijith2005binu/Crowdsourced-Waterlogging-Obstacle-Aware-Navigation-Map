import { useState, type FormEvent } from "react";
import { api, setTokens } from "../lib/api";

type Props = {
  onClose: () => void;
  onAuthenticated: (pseudonym: string) => void;
};

export default function AuthDialog({ onClose, onAuthenticated }: Props) {
  const [registering, setRegistering] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pseudonym, setPseudonym] = useState("");
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const tokens = registering
        ? await api.register({ email, password, pseudonym, dpdp_consent: consent })
        : await api.login({ email, password });
      setTokens(tokens.access_token, tokens.refresh_token);
      const profile = await api.me();
      onAuthenticated(profile.pseudonym || pseudonym || email);
    } catch (e) {
      setError((e as Error).message || "Could not sign in");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[80] grid place-items-center bg-black/60 p-4" role="presentation">
      <form onSubmit={submit} className="w-full max-w-sm space-y-3 rounded-xl border border-slate-700 bg-slate-900 p-5 text-slate-100 shadow-2xl" aria-label={registering ? "Create account" : "Sign in"}>
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">{registering ? "Create account" : "Sign in"}</h2>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-white" aria-label="Close">✕</button>
        </div>
        <label className="block text-xs text-slate-300">Email
          <input required type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} className="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-3 py-2 text-sm" />
        </label>
        {registering && <label className="block text-xs text-slate-300">Display name
          <input required minLength={3} maxLength={64} value={pseudonym} onChange={(e) => setPseudonym(e.target.value)} className="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-3 py-2 text-sm" />
        </label>}
        <label className="block text-xs text-slate-300">Password
          <input required type="password" minLength={8} autoComplete={registering ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} className="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-3 py-2 text-sm" />
        </label>
        {registering && <label className="flex items-start gap-2 text-xs text-slate-300">
          <input required type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} className="mt-0.5" />
          I consent to the collection and processing of data needed to operate hazard reporting.
        </label>}
        {error && <p role="alert" className="text-xs text-red-300">{error}</p>}
        <button disabled={busy || (registering && !consent)} className="w-full rounded bg-cyan-600 px-3 py-2 text-sm font-semibold disabled:opacity-50">{busy ? "Please wait…" : registering ? "Create account" : "Sign in"}</button>
        <button type="button" onClick={() => { setRegistering((value) => !value); setError(""); }} className="w-full text-xs text-cyan-300">
          {registering ? "Already have an account? Sign in" : "New here? Create an account"}
        </button>
      </form>
    </div>
  );
}
