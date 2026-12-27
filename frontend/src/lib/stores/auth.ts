import { writable, derived } from "svelte/store";
import { clearSnapshots } from "$lib/device-snapshot";
import { forgetSharedReads, notifySignedOut } from "$lib/api";

export type Role = "owner" | "manager" | "cashier" | "stock_counter" | "auditor";

export interface User {
    id: number;
    email: string | null;
    username: string | null;
    display_name: string;
    must_change_password: boolean;
    permissions: string[];
    business_name: string;
    business_address?: string | null;
    tin?: string | null;
    vat_status: string;
    sells_meat: boolean;
    sells_fish: boolean;
    sells_retail: boolean;
    sells_veggies: boolean;
    onboarding_completed: boolean;
    role: Role;
    context: {
        membership_id: number;
        organization_id: number;
        organization_name: string;
        branch_id: number | null;
        branch_name: string | null;
        role: Role;
    };
}

function createAuthStore() {
    const { subscribe, set, update } = writable<User | null>(null);

    return {
        subscribe,
        set,
        login(user: User, token: string, refreshToken?: string) {
            localStorage.setItem("access_token", token);
            if (refreshToken) localStorage.setItem("refresh_token", refreshToken);
            set(user);
        },
        logout() {
            forgetSharedReads();
            notifySignedOut();
            localStorage.removeItem("access_token");
            localStorage.removeItem("refresh_token");
            void clearSnapshots();
            set(null);
        },
        update,
    };
}

export const auth = createAuthStore();
export const isAuthenticated = derived(auth, ($auth) => $auth !== null);
