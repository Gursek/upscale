import { writable } from "svelte/store";
import { apiJson } from "$lib/api";

export type BranchOption = { id: number; code: string; name: string };

export type BranchState = {
    loaded: boolean;
    branches: BranchOption[];
    /** Set when the signed-in person's login is tied to one branch. */
    fixedBranchId: number | null;
};

const LAST_BRANCH_KEY = "last_branch_id";

export const branchState = writable<BranchState>({ loaded: false, branches: [], fixedBranchId: null });

let pending: Promise<BranchState> | null = null;
let pendingFor: string | null = null;

/** Loads once per signed-in session (a PIN switch gets a fresh list). */
export function loadBranches(force = false): Promise<BranchState> {
    const session = typeof localStorage !== "undefined" ? localStorage.getItem("access_token") : null;
    if (pending && !force && pendingFor === session) return pending;
    pendingFor = session;
    pending = apiJson<{ branches: BranchOption[]; fixed_branch_id: number | null }>("/branches/")
        .then((data) => {
            const state = { loaded: true, branches: data.branches, fixedBranchId: data.fixed_branch_id };
            branchState.set(state);
            return state;
        })
        .catch(() => {
            pending = null;
            const state = { loaded: true, branches: [], fixedBranchId: null };
            branchState.set(state);
            return state;
        });
    return pending;
}

/** True when the person must pick: org-wide login and more than one branch. */
export function needsBranchPick(state: BranchState) {
    return state.fixedBranchId === null && state.branches.length > 1;
}

export function branchName(state: BranchState, id: number | null | undefined) {
    return state.branches.find((b) => b.id === id)?.name ?? (id ? `Branch ${id}` : "");
}

/** The branch to preselect: the last one used here, if still available. */
export function defaultBranchId(state: BranchState): string {
    if (state.fixedBranchId !== null) return String(state.fixedBranchId);
    if (state.branches.length === 1) return String(state.branches[0].id);
    const last = typeof localStorage !== "undefined" ? localStorage.getItem(LAST_BRANCH_KEY) : null;
    if (last && state.branches.some((b) => String(b.id) === last)) return last;
    return "";
}

export function rememberBranch(id: string | number | null | undefined) {
    if (id && typeof localStorage !== "undefined") localStorage.setItem(LAST_BRANCH_KEY, String(id));
}

/** Value for a request body: the picked branch, or nothing so the server decides. */
export function branchPayload(value: string): number | undefined {
    return value ? Number(value) : undefined;
}
