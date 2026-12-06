import { writable } from "svelte/store";
import { apiJson } from "$lib/api";

export type TerminalOption = { id: number; branch_id: number; code: string; name: string; status: string };

const LAST_TERMINAL_KEY = "last_reading_terminal_id";

/** Terminals the signed-in person can see, retired ones left out. */
export const terminalState = writable<{ loaded: boolean; terminals: TerminalOption[] }>({
    loaded: false,
    terminals: [],
});

let pending: Promise<TerminalOption[]> | null = null;
let pendingFor: string | null = null;

export function loadTerminals(force = false): Promise<TerminalOption[]> {
    const session = typeof localStorage !== "undefined" ? localStorage.getItem("access_token") : null;
    if (pending && !force && pendingFor === session) return pending;
    pendingFor = session;
    pending = apiJson<TerminalOption[]>("/terminals/")
        .then((all) => {
            const terminals = all.filter((t) => t.status !== "retired");
            terminalState.set({ loaded: true, terminals });
            return terminals;
        })
        .catch(() => {
            pending = null;
            terminalState.set({ loaded: true, terminals: [] });
            return [];
        });
    return pending;
}

/** Readings are per terminal: a choice is needed only when there are several. */
export function needsTerminalPick(terminals: TerminalOption[]) {
    return terminals.length > 1;
}

export function defaultTerminalId(terminals: TerminalOption[]): string {
    if (terminals.length === 1) return String(terminals[0].id);
    const last = typeof localStorage !== "undefined" ? localStorage.getItem(LAST_TERMINAL_KEY) : null;
    return last && terminals.some((t) => String(t.id) === last) ? last : "";
}

export function rememberTerminal(id: string) {
    if (id && typeof localStorage !== "undefined") localStorage.setItem(LAST_TERMINAL_KEY, id);
}

/** Request body part: the chosen terminal, or nothing so the server picks the only one. */
export function terminalPayload(value: string): { terminal_id?: number } {
    return value ? { terminal_id: Number(value) } : {};
}

export function terminalLabel(reading: { terminal_code?: string | null; terminal_name?: string | null }) {
    if (!reading.terminal_code) return "All terminals";
    return reading.terminal_name ? `${reading.terminal_name} (${reading.terminal_code})` : reading.terminal_code;
}
