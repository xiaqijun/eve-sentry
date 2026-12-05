import type { AuthUser } from "./types";

export function isSeatAccount(userId: string): boolean {
  return userId.startsWith("seat:");
}

export function accountName(user: Pick<AuthUser, "user_id" | "username" | "display_name">): string {
  return isSeatAccount(user.user_id) ? user.display_name?.trim() || user.user_id : user.username;
}
