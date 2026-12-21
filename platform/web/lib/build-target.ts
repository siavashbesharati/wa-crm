/**
 * Build-time switch, not a runtime one.
 *
 * `platform/web/scripts/desktop-build.mjs` sets NEXT_PUBLIC_DESKTOP=1, so Next inlines it into
 * the bundle and the desktop export contains no reference to the hosted marketing site, Google
 * Tag Manager, or third-party CDNs. A customer machine is expected to work offline, so anything
 * gated here must fail closed rather than fall back to a network request.
 */
export const IS_DESKTOP = process.env.NEXT_PUBLIC_DESKTOP === "1";
