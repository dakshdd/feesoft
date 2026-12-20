DAKSH D ERP - SGN SCHOOL CONSOLIDATED UPDATE
20 December 2026

SOURCE: SGN_SCHOOL(3).rar.
This is an overlay/update ZIP, not a complete fresh installation. It contains
only files changed during the review. No student photos, MongoDB dumps, .env,
.git, virtual environment, cached files, or test folder are included.

INSTALLATION (WINDOWS)
1. Stop the local ERP and back up the existing SGN_SCHOOL folder and database.
2. Extract this ZIP to a temporary folder.
3. Copy the CONTENTS of the extracted SGN_SCHOOL folder into:
   D:\SGN-ONLINE\SGN_SCHOOL
   Accept Replace for the existing matching files. Do not delete the old folder.
   Make sure the hidden .gitignore file is copied too.
4. Keep your existing MongoDB URI, configuration, school/session records and
   static assets. Keep the current requirements.txt and run the usual local app:
      cd /d D:\SGN-ONLINE\SGN_SCHOOL
      python main.py
5. Refresh the browser completely (Ctrl+F5) and sign in again.
6. In Security > User Permissions, select Clerk, select the intended account
   and school, enable View for each allowed menu, then the desired Add/Edit/
   Print permissions, and Save. The 10 Accounts menus are retained.
7. Test the smoke-test checklist below before pushing the changes to Render.

FIXES
- Accounts menu order and routing retained from the supplied latest RAR.
- Hide unavailable Clerk submenus and the empty Accounts head; hide empty
  restricted Admin module heads. Keep all authorised Super Admin sections.
- Student Details and Student Modify remain independent Clerk rights.
  Student Modify now preserves the original confirmed/pending/rejected state;
  only Admin can change status. View-only users cannot save/print without
  the appropriate right. Existing EWS approval is preserved on Clerk edits.
- Ledger student search works with Ledger View independently of Fee Entry.
  Receipt printing requires Receipt View + Print, not Fee Entry View.
  A payment remains saved with a success message when printing is denied.
  Hide disallowed receipt/report export and print UI controls.
- Fee Reminder includes earlier academic-session arrears as well as previous
  months. No change to the six existing WhatsApp template parameters.
- Duplicate receipt route registration removed.
- Attendance/marks/homework write requests protected by CSRF. Homework delete
  uses POST; disallowed teacher actions are hidden. Existing school/class
  constraints remain. Attendance and admission image access uses scoped URLs.
- Raw static/uploads paths are blocked; old images can still be read through
  permitted school/session student routes. Ambiguous duplicate admission codes
  across schools will not expose old globally-keyed photos.
- Old compatibility mobile ledger URLs remain, but anonymous data access is
  removed. Parents need their active student admission code/password; staff
  need the relevant entitlement. Old transaction records without explicit
  school/session metadata are not displayed on that legacy screen. Nothing
  is deleted. Reconciliation is needed for such historical records.
- Web login throttle: 12 attempts per identity per 15-minute time window.
  Uses web_login_attempts collection (automatic TTL index if permitted).
- No shared default session key or hardcoded seed/demo passwords. Optional
  seed/setup scripts ask for password if manually run; do not run them for
  an existing installation. Existing users/password hashes are not changed.
- Legacy standalone parent_login.py no longer carries default gateway keys;
  it is NOT a replacement for the separately deployed SGN_PARENT project.
- Correct Linux case-sensitive PDF/image paths.

IMPORTANT BEFORE ONLINE DEPLOYMENT
Set FLASK_SECRET_KEY to your existing strong, private persistent secret in
Render Environment if it is already configured. If you were using an
insecure default or no secret, generate a new one locally:
    python -c "import secrets; print(secrets.token_hex(32))"
Set the generated value in Render Environment, not in Git. Do not publish it.
Changing the key logs existing browser sessions out once. Local execution
without an environment secret creates a private .sgn_session_key file; do
not share or commit it. Keep the same secure key across Render deployments.
No manual MongoDB data migration or schema reset is included.
The .gitignore changes prevent new private uploads and credentials from
being inadvertently staged. They do NOT remove already tracked files from
Git/history. Back up existing photos; do not remove tracked photos from
deployment until you have safely migrated them and verified access.
Separate SGN_PARENT and SGN_MOBILE source/apps were not part of the archive;
test their integration before deploying this web update. In particular,
the old ledger WebView now requires authentication if it relied on public URLs.

TESTED OFFLINE (no live DB access)
- Python syntax: 68 root modules.
- Jinja syntax: 73 HTML and 20 complete embedded templates.
- Static JavaScript syntax.
- Static routing: 40 blueprints, 138 named endpoints; no duplicate method/path.
  Older inactive files still contain unused URL references; not rewritten.
- Rendered all 1,024 Clerk menu View combinations and legacy grants.
- Rendered restricted Admin heads individually and all Super Admin heads.
- Synthetic Clerk status changes and EWS approval preservation.
- Synthetic ledger/fee arrears, discount, transport zero-month, partial and
  cancelled payments, outstanding calculation and balanced Tally XML.
- Synthetic legacy ledger access ownership and session-key behavior.
These are code-level and synthetic tests, not production end-to-end tests.

LOCAL SMOKE TEST BEFORE GIT PUSH
[ ] Admin / Clerk / Teacher login and logout.
[ ] Each of 10 Accounts menu pages: with and without View permission.
[ ] Clerk Student Details: find student and view details.
[ ] Clerk Student Modify: view, edit, save confirmed student with Edit enabled;
    verify no status change, and View-only cannot modify.
[ ] Student Ledger-only Clerk can search; Receipt-only Clerk can reprint.
[ ] Fee Entry-only Clerk can save payment and sees success.
    Use a test student/test DB for payment; don't create a real duplicate receipt.
[ ] Daily Report, Defaulter Report, Class Report, Fee Reminder, Tally.
[ ] Teacher Attendance save, Marks Entry save, Homework add/edit/delete.
[ ] Parent portal and mobile app login/ledger/receipt/attendance.
[ ] School-group and academic-session switching, photos, transport, exam,
    library, expenses, payroll and existing UPI/Razorpay flow.
[ ] git status; review changed files and make sure private files aren't staged.
After verifying locally, deploy to Render using your normal Git process.

ROLLBACK: restore replaced files from your backup if a regression is found;
preserve live database changes. Do not reset MongoDB. If a new login-attempt
collection exists, it can remain; no existing student collections are removed.
