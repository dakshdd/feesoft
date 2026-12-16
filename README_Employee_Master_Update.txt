DAKSH D SCHOOL ERP - TEACHER / STAFF EMPLOYEE MASTER UPDATE

INSTALLATION
1. Back up D:\SGN-ONLINE\SGN_SCHOOL and use a test database first.
2. Install the previously provided Super Admin User Management Update first
   if it is not already installed (the revised teacher login reads hashes
   from the users collection rather than the old teacher master).
3. Extract this ZIP into SGN_SCHOOL. Replace teachers_staff.py and add
   employee_staff_details.py. Copy the three employee_staff_*.html files into
   the existing templates folder; do NOT replace/delete that folder.
4. Restart Flask. Use Accounts > Teachers & Staff in Super Admin login.
   The existing menu/URL and main.py/base.html are unchanged.
5. Test locally, then upload the changed files to GitHub/Render:
   git add teachers_staff.py employee_staff_details.py templates/employee_staff_form.html templates/employee_staff_list.html templates/employee_staff_style.html
   git commit -m "Expand Teacher and Staff Employee Master"
   git push

FEATURES
- Automatically assigned school-wise employee code, generated when adding a
  new employee or first modifying an older record.
- Personal: photograph, name, DOB, gender, blood group, marital status,
  nationality, father/spouse name, optional Aadhaar and PAN.
- Contact: mobile, alternative mobile, email, emergency contact/relation,
  correspondence and permanent addresses.
- Employment: Teacher/Staff, designation, department, employment type,
  joining, confirmation and leaving dates, active/inactive, remarks.
- Qualification: highest qualification, specialization, training, institute,
  passing year, experience, previous employer.
- Teaching assignment: subject, class, section, additional subjects/duties.
  Non-teaching staff may leave these fields blank. Existing class/subject
  values are preserved; dropdown uses configured classes/subjects and
  legacy fallbacks. Teacher portal login requires class and section.
- Salary and bank: existing numeric monthly salary (payroll default),
  bank name, holder, account, IFSC, branch, UAN/ESI. Payroll Master still
  controls actual salary setup, calculations, payments and slips.
- Document upload/checklist: Aadhaar, PAN, qualification, training,
  experience, appointment, police verification, bank, medical and other.
  Optional uploads PDF/JPG/PNG/WEBP: 3 MB per document, 12 MB combined,
  20 MB total request. A new replacement of a previously verified file
  needs re-verification. Employee photo uses existing secure photo utility.
  Employee document and photo collections auto-created in MongoDB.
- Saved files can be individually downloaded in Super Admin. Search by
  name, employee code, mobile or designation. View, Edit, Print and
  Deactivate. Filters for type and status. Sensitive identity and bank
  identifiers masked in read-only view and print.

COMPATIBILITY AND SECURITY
- Keeps existing teachers collection, _id employee identity, name/type/
  subject/class/section/joining_date/salary/status keys used in attendance,
  timetable and payroll. No bulk record migration and no existing salary
  or attendance transactions altered.
- Account access remains Super Admin only, as the existing menu intended.
  New teaching staff may optionally create a linked teacher login with
  password 9-12 characters; new non-teaching staff do not get an automatic
  login. Records without login use an internal unique username solely
  because the existing teachers collection has a unique username index.
  That internal identifier is not a user account.
- Existing linked login is preserved. Name/assigned class and section are
  synchronized to the linked teacher user; username, password and permissions
  are not changed by Edit. Manage credential changes in Security.
- Inactivation disables linked login, returns staff out of active payroll/
  attendance roster, retains history. Confirmed reactivation of employment
  does NOT automatically enable an account disabled manually; enable via
  Security if appropriate. Converting teaching employee to non-teaching
  staff disables the linked teacher login. Delete URL no longer deletes
  staff or users; the list offers a POST Deactivate action.
- Legacy SCH001 staff remain accessible under SCHOOL001 as the current
  payroll does. No automatic school migration. Creating a new login on a
  legacy SCH001 employee from SCHOOL001 is blocked pending school/account
  mapping review. New employees use the current school ID.
- Documents are private school-scoped MongoDB records. File format checks
  are included, not malware scanning. Restrict DB/backup access and use
  HTTPS. Old replacement files are retained (no destructive cleanup); set
  a retention process before storing real staff documents.
- Username/login creation and staff profile synchronization use separate
  MongoDB writes; if a database error occurs, check the employee and linked
  Security account before retrying. There is explicit warning on uncertain
  account creation/synchronization, not an automatic retry.

VALIDATION
Python compiled. Jinja templates rendered, mock add/edit/inactive flows
passed, teacher login/password preservation, staff with no login, sensitive
ID masking, upload validation, read/print templates, document/photo downloads
and cross-school/Super Admin access guards passed. Live Flask, MongoDB Atlas,
Payroll, Teacher Portal, Mobile and Render deployments have not been tested.
