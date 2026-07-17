// API base URL. `window.__API_URL__` is an optional external injection point;
// otherwise the current page origin is used. Every module builds request URLs
// from this constant.
export const API_URL =
    window.__API_URL__ ||
    window.location.origin;
