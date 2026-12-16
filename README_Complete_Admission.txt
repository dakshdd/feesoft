DAKSH D SCHOOL ERP | COMPLETE NEW ADMISSION & REGISTRATION UPDATE

INSTALLATION
1. Back up your current D:\SGN-ONLINE\SGN_SCHOOL folder and your test database.
2. Extract this ZIP direct into SGN_SCHOOL. Preserve the templates\ folder.
   Copy/replace the included .py files and add the four admission HTML files
   to the existing templates folder. Do not delete the other templates.
3. Restart your existing Flask application. Use the active session (2027-28
   or later) with complete fee structures and Transport Master configured.
4. Test locally against a test database before uploading to GitHub/Render.
   This is a cumulative update: it includes the previous EWS / Bus Master
   files; you do not need to install that ZIP separately.
5. Transport Master: Add Bus Number, then New Admission: select Transport
   Yes, stand, bus, starting month. Configuration and existing records remain.

FEATURES
- Student, admission and class details, PEN/APAAR, nationality, blood group,
  mother tongue, medical/allergy, optional special needs/support.
- Previous school, class, transfer certificate number/date, result.
- Both parents' names, mobile, occupations, education, salary and Aadhaar;
  primary/alternate/emergency contact, email, guardian, sibling and addresses.
- Category GEN/OBC/SC/ST/EWS/STAFF/AREA; EWS non-transport fees zero.
  EWS discount and planned deposit are zero; STAFF and AREA normal fees.
- Transport yes/no, stand, school-level bus dropdown, route number,
  pickup/drop point, start month. Earlier transport months are zero;
  charges in later months use the configured percentages. Route number and
  pickup/drop points are descriptive fields, not separate route masters.
- Concession type, amount, reason and approving account. Refundable
  deposit is informational only (not included in fee totals, no collection
  or refund transaction). Discount requires a type and reason.
- Document checklist, optional PDF/JPG/PNG/WEBP uploads, verification by
  admin. 3 MB per file, 12 MB combined, 20 MB maximum request.
  Student photo uses existing photo upload. Document files are stored in
  MongoDB admission_document_blobs and referenced from the student record.
  Download from Modify Admission only as an authorized admin of that school.
  New replacement uploads of previously verified files require re-verification.
  Verification checkbox records staff review of original documents; it does
  not independently authenticate the documents. Basic file signature/image
  validation is included, not malware scanning. Files are sensitive:
  restrict database access, backup access and use HTTPS.
- Office inquiry number, remarks, status, taken by and approved by accounts.
  Admin can save Confirmed, Pending or Rejected; clerk may submit Pending
  only. Pending/rejected stay outside Active roster, fee collection, marks
  and attendance; no parent password issued. Modify Admission shows up to
  100 pending/rejected applications and searchable status. Admin can confirm
  an application there; a new parent password is shown once. Confirmed
  students must use existing TC/withdrawal rather than rejection here.
- Modify Admission: all new fields, photo, document verification/download,
  full print registration form (IDs masked); parent confirmation remains
  separate. Prior data remains intact; no bulk changes to records.
- Class, fee and transport charges are locked for edits once payments or
  scheduled transport changes exist. Use existing Student Transport
  Management for later scheduled changes. Current fee configuration applies
  when confirming an application. Promotion retains permanent profile and
  document references, EWS exemption, resets transport starting month.

COMPATIBILITY AND LIMITATIONS
Based on your SGN_SCHOOL(2).rar and previous EWS/Bus Master update. The
super-admin/user-management files and main.py/base.html are untouched.
If you have edited app.py, student_crud.py, student_promotion.py or
transport_settings.py after the previous upload, merge your latest changes
instead of overwriting blindly. No new package install expected: uses the
existing Flask, MongoDB and Pillow dependencies.
New MongoDB collection is created as needed. Older replacement document blobs
are not automatically deleted to preserve records and promoted references.
Review a retention policy for old documents before storing production data.
Pending status and parent authentication must be tested with your separately
deployed SGN_PARENT app before production. No changes are made to SGN_PARENT
or SGN_MOBILE by this update.

VALIDATION
Python compilation, Jinja template rendering, mocked admission and
modification tests (category/EWS, transport starting month, school-scoped bus,
document checks, pending/confirmed/rejected status, password generation)
and JavaScript live fee calculation checks passed. Live Flask, MongoDB,
parent/mobile and Render deployment testing have not been performed here.

SUGGESTED LOCAL TESTS
- Add Bus Number; verify new & modify dropdown.
- Save EWS with transport starting August, verify nontransport head zero.
- Save STAFF/AREA, verify normal class structure.
- Save Pending, ensure fee roster excluded; confirm as admin, verify login.
- Upload sample, non-sensitive test PDF then verify and download; print
  registration and check masked IDs. Test with a clerk to ensure restricted.
- Check existing paid admission profile edit; changes to fee/class/transport
  should remain blocked. Run promotion preview for EWS student.
