type ConfigTree = Record<string, any>;

// Send only fields edited in this page, so another page's saved values survive.
export function buildConfigPatch(baseline: ConfigTree, draft: ConfigTree): ConfigTree {
  const patch: ConfigTree = {};
  for (const [key, value] of Object.entries(draft)) {
    const previous = baseline[key];
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      const nested = buildConfigPatch(previous || {}, value);
      if (Object.keys(nested).length) patch[key] = nested;
    } else if (value !== previous) {
      patch[key] = value;
    }
  }
  return patch;
}
