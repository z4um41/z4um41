## 1. Implement and test
- [x] Separate status from six paginated histories and full-record detail reads.
- [x] Expose limits, cursors, live-page consistency and errors.
- [x] Prevent overlapping and hidden/detail polling.
- [x] Verify Python and Node regression tests.
- [x] Execute SQL/API traversal against disposable local PostgreSQL.
- [x] Verify a large synthetic fixture in an actual browser (Chrome, 2026-11-14; 10,000 archive records, 50 per page, detail and page retention).
- [ ] Obtain peer review.

## 1a. Review follow-up (#61)
- [x] State when initial status failure stops polling and verify manual recovery.
- [x] Validate all five numeric detail routes before database access.
- [ ] Obtain peer review of these follow-up changes.

## 2. Release evidence
- [ ] Deploy and verify the admin service.
- [ ] Perform a bounded live archive-page/detail check, closing the #53 verification gap.
- [ ] Record evidence and remaining performance limitations on #57.
