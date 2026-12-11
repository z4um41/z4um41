## 1. Repair
- [x] Reproduce malformed archive handlers using the actual page's table function.
- [x] Encode the JSON argument for its HTML attribute context.
- [x] Verify ordinary and adversarial string IDs and numeric turn/work IDs.
- [ ] Obtain peer review and deploy.
- [ ] Verify an archive row in the live operator UI.

Run the standalone regression with `node --test tests/admin_archive_click.test.cjs`.
It executes the real table function and decoded handler in Node VM contexts;
it checks the attribute shape but is not a browser or live-service test.
