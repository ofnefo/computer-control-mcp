# Choosing a tool

List the current client's servers and inspect the tools it exposes. Call `computer_route` with the app name and only the server IDs. Never paste connection strings, environment variables, client config or credentials. With no app, the result lists built-in profiles. For a custom integration pass its exact ID as the app and include it in the inventory.

```json
{"app":"Microsoft Excel","available_mcp":["excel-mcp","github"]}
```

The example matches `excel-mcp`. Read the workbook and sheet identity before editing. A server name alone says nothing about write access, current document, supported formats or bridge health. A disconnected bridge calls for diagnosis. A permission denial ends that action. The planner does not start programs, read MCP configuration, call servers or grant rights.

| Goal | First check | Verification |
| --- | --- | --- |
| REAPER to FL Studio | Inspect project tempo, render range, routing and plugin state through ReaScript. Use a copy and a separate output directory. | Compare MIDI start, WAV alignment, channel count, tails and peak levels. Keep the master out of the stem sum. |
| Photoshop or Illustrator | Inspect document ID, layer tree and artboards through the bridge or scripting. | Reopen the editable file and check masks, vector paths and rendered output independently. |
| Blender or CAD | Check scene, units, linked resources and output path. Use background processing for isolated exports. | Reopen a copy and inspect geometry and a proof render. |
| After Effects, Premiere or Resolve | Confirm project, timeline, frame rate, linked media and render range. | Check first and last frames, transitions and sound sync. |
| Office or cloud documents | Identify the file and revision. Preserve macros and live formulas when choosing a library. | Read back edited cells or objects and render affected pages. |
| Web application | Use a site API or dedicated browser profile. Confirm origin and account scope. | Check the resulting record or URL before retrying. |
| Unfamiliar desktop app | Inspect its supported scripting, CLI help or CLI-Anything catalog. Test a read on a copy before building a wrapper. | Check actual output. Use leased Windows UI only for remaining interactive work. |

For a shared window, reserve its exact identity before interactive writes, including writes through a bridge. A new dialog is a separate target. Never interpret a missing integration as permission for physical input.

## Small UI reads

Use `computer_observe(interactive_only=true)` for controls, `skeleton=true` for a shallow tree, or `surface` and `root_ref` for one area. The last matching observation can be reused for one second within one server and lease. A local action or query invalidates it. Use `use_cache=false` to verify external changes or recover from a stale ref.

All `computer_query` calls need the current owner, window ID and token. Use non-sensitive labels only. Filters including text and value may appear in backend arguments. Returned fields and snapshots can contain private data.

- `find` takes role, name, native_id, text, value or description. Use exact matching and inspect the match count. The pinned backend returns qualified references in `data.matches[].ref_id`.
- `get` reads text, value, title, bounds, role or states by ref. `is` checks visible, enabled, checked, focused, expanded or selected.
- `wait` accepts a ref and predicate or window-scoped text. Use 100–15000 ms. A timeout does not establish that a previous write failed.

## Reusable steps

Save this example for the opt-in test fixture only.

```json
{
  "owner": "example-agent",
  "operation": "save",
  "recipe_id": "fixture-demo",
  "steps": [
    {"action": "set-value", "locator": {"name": "Control input"}, "param": "sample"},
    {"action": "click", "locator": {"name": "Apply fixture"}}
  ]
}
```

1. Recipes live in the private shared state directory under `recipes/`. Use unique IDs. Save replaces the same ID. List, inspect and delete operate on this shared store. The owner label does not isolate files. Keep labels, descriptions and parameter names free of private data.
2. Inspect the steps and confirm the intended window. An app hint is descriptive only. Acquire its lease. Pass owner, window ID, token and recipe ID to `dry_run`. This resolves existing controls without acting. Split flows when later controls appear only after earlier actions.
3. For an authorized `run` supply `params` such as `{"sample":"demo"}` at runtime. Never put literal input in saved steps. Actions use fresh exact locators with name or native_id, optionally role and description. Each recipe accepts 1–30 steps. A wait step checks a resolved element with exists, visible, enabled or actionable.
4. Only a successful search with zero results may retry, up to three times. Ambiguous results, guard refusals and action errors stop execution. Earlier steps stay applied. Check `steps_completed` and inspect the application before recovery. Never replay a send, purchase or save blindly.
5. Verify the resulting field or artifact independently. Release the lease in a finally block. Keep captures local, remove temporary material under your retention policy and review exact files before sharing.
