DAKSH D SCHOOL ERP - SUPER ADMIN USER MANAGEMENT UPDATE
=====================================================
Source baseline: SGN_SCHOOL(2).rar uploaded 16 Dec 2026.
This is an update package, not the entire ERP. No database credentials,
environment files, real passwords or student records are included.

INSTALL
1. Back up D:\SGN-ONLINE\SGN_SCHOOL and your MongoDB database.
2. Close the local Flask server if it is running.
3. Extract this ZIP directly inside D:\SGN-ONLINE\SGN_SCHOOL.
   Keep the templates folder intact; replace the existing files when asked.
4. Run your usual School ERP server (python main.py) and sign in again
   using the current Super Admin account.
5. Open Security > User Management.
6. Test the actions below with a spare test account before GitHub/Render upload.

WHAT WAS ADDED
- Staff & account users: all registered admin, teacher, clerk and legacy
  parent user account entries, with school, role, status, username and search.
  Only the permanent database Super Admin may access this section.
- Staff account detail: reset password (manual or secure generated 12-character
  password), change username, activate/disable login, existing User Permissions.
  Super Admin's own account remains protected in My Account.
- Parent logins: select school, see active student/admission login IDs for the
  configured active session, reset existing parent password hash (6 digits).
  Parent admission IDs and student enrollment are not modified.
  Standalone SGN_PARENT was not supplied, so verify parent login after reset.
  Legacy user-collection parent entries are listed for reference, not edited.
- Last login: starts recording new successful staff web and mobile sign-ins
  in IST. Existing accounts have no retrospective login data.
- Audit Log: records successful target account actions, no plaintext passwords.
- Generated password is shown on the successful reset response only; it is not
  stored in plain text. It is not an expiring or forced-change password.
- Current Super Admin password is required to confirm each account change.
- Staff web and mobile sessions are invalidated after reset, disable, enable
  or username change; the user signs in again. Previously active teacher
  sessions without the new account version may need to sign in again.
- Username rename preserves school/role-based grants and linked teacher
  username in a MongoDB transaction. Atlas or a replica set is required;
  a standalone MongoDB server cannot perform this rename. Reset and account
  access changes do not require a multi-document transaction.

TEST BEFORE DEPLOYMENT
1. Super Admin sees the new menu; other roles must not see or open it.
2. Search a test clerk/teacher; reset the password manually; old password
   fails, new password works; disabled account must fail login.
3. Generate a new password; copy it privately. Do not save it in a shared file.
4. Rename test teacher using Atlas. Verify teacher's permissions, linked record,
   new login and School ERP staff dashboard; old login must fail.
5. If logged into a staff account in the Android app, reset/disable on web;
   verify the session is rejected on the next API request and sign in again.
6. Confirm Parent login against the standalone Parent Portal and mobile app
   after resetting a test admission account. Do not change enrollment status.
7. Verify last login and audit events, including target user, password reset,
   username change, disable and re-enable.
8. Keep FLASK_SECRET_KEY and MONGO_URI securely configured on Render.
   Do not upload .env or credentials to GitHub.
9. If an existing session is rejected, log out and sign in again.

VALIDATION PERFORMED
- Python compilation of all five Python modules.
- Jinja2 compile and synthetic-data rendering of the new screens.
- Isolated tests with mocked Flask and MongoDB: owner-only access, CSRF,
  protected owner, confirmation, password generation/hash update flow,
  reset version invalidation, active/inactive, duplicate username,
  linked permissions/teacher rename, simulated transactional rollback,
  scoped student parent reset, stale web session guard.
- Production Flask/PyMongo and live MongoDB/Render were NOT tested because
  required packages/live deployment were not available here.
  The standalone Flutter and Parent Portal integration was not run.

FILES IN ZIP
main.py
mobile_staff.py
security_admin.py
teacher_login.py
user_management.py
templates\base.html
templates\security_permissions.html
templates\security_audit.html
templates\security_users_layout.html
templates\security_users.html
templates\security_user_detail.html
templates\security_parent_user.html
templates\security_password_once.html

GITHUB (after local verification)
cd /d D:\SGN-ONLINE\SGN_SCHOOL
git status
git add main.py mobile_staff.py security_admin.py teacher_login.py user_management.py templates/base.html templates/security_permissions.html templates/security_audit.html templates/security_users_layout.html templates/security_users.html templates/security_user_detail.html templates/security_parent_user.html templates/security_password_once.html
git commit -m "Add secure Super Admin user management"
git push origin main

Do not replace the independent SGN_PARENT or SGN_MOBILE projects with these files.
