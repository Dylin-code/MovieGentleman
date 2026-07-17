// Shared, cross-module mutable state.
//
// ES module imports are live but read-only from the importer's side, so any
// scalar that must be *reassigned* by more than one module lives as a field on
// the exported `state` object (assigning `state.x = ...` works across modules;
// assigning an imported binding does not). Collections that are only mutated in
// place (Map/Set) can be exported directly and shared by reference.

export const state = {
    // The movie currently open in the detail overlay. Written by player.openDetail;
    // read by player, preview, tag/actress/rating edits and single-movie actions.
    currentMovieId: null,
    // Tag-editing selections. Both openDetail (player) and the tag editor (tags.js)
    // reset these to fresh Sets, so they must be reassignable → fields here.
    originalTagIds: new Set(),
    editingTagIds: new Set(),
};

// Sprite-sheet hover previews (D10): movieId -> meta object, or null when the
// backend answered 404 (no sprite yet — use the /preview fallback). Mutated in
// place by player (openDetail delete) and preview (has/get/set).
export const spriteMetaCache = new Map();
