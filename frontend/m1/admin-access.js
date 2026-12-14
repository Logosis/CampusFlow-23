export const hasGlobalGrant = (identity, code) => identity.grants.some(
  grant => grant.permissionCode === code && grant.scope.type === "GLOBAL"
);

export const hasAdminAccess = identity => [
  "m1.config.read", "m1.config.manage", "d.rbac.read", "d.rbac.manage",
].some(code => hasGlobalGrant(identity, code)) || canOpenFacilities(identity);

export const canOpenFacilities = identity => {
  const codes = new Set(identity.grants.map(grant => grant.permissionCode));
  return codes.has("d.master.read") && (
    codes.has("d.master.manage") || codes.has("m1.opening.read") || codes.has("m1.opening.manage")
  );
};

export const canReadUsage = identity => identity.grants.some(grant => grant.permissionCode === "m1.usage.read");
