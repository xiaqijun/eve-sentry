import { matchRoutes, Navigate } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { router } from "./router";
import { ProtectedRoute } from "./features/auth/RouteGuards";

describe("management routes", () => {
  it("requires the administrator guard on the BOT integration route", () => {
    const matches = matchRoutes(router.routes, "/admin/bot-integrations");
    expect(matches?.[matches.length - 1]?.route.element).toMatchObject({ type: ProtectedRoute, props: { admin: true } });
  });
  it.each(["/reports", "/reports/history", "/admin/audit"])(
    "rejects direct navigation to the retired page %s",
    (path) => {
      expect(matchRoutes(router.routes, path)).toBeNull();
    },
  );

  it.each(["/account", "/account/keys", "/account/security"])(
    "redirects %s to account settings",
    (path) => {
      const matches = matchRoutes(router.routes, path);
      const route = matches?.[matches.length - 1]?.route;
      expect(route?.element).toMatchObject({
        type: ProtectedRoute,
        props: {
          children: { type: Navigate, props: { to: "/dashboard", replace: true, state: { openAccountSettings: true } } },
        },
      });
    },
  );

  it.each(["/", "/dashboard", "/admin/users", "/admin/clients", "/admin/esi-gateway"])(
    "keeps the management page %s available",
    (path) => {
      expect(matchRoutes(router.routes, path)).not.toBeNull();
    },
  );
});
