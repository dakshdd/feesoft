"""Safely add Student Complete Details to the existing admin Accounts menu."""
from pathlib import Path
import re
import shutil
import sys

ROOT=Path(__file__).resolve().parent
BASE=ROOT/"templates"/"base.html"
ITEM='''                        {% if admin_menu_allowed('student_crud_bp.complete_details') %}<li><a class="nav-link text-white" href="{{ url_for('student_crud_bp.complete_details') }}"
                                target="contentFrame">📋 Student Complete Details</a></li>{% endif %}'''


def patch_menu(text):
    start=re.search(r'<div\b[^>]*\bid\s*=\s*["\']accountsMenu["\'][^>]*>',text,flags=re.I)
    if not start:
        raise ValueError("Admin Accounts menu (accountsMenu) not found; no changes made.")
    ul=re.search(r'<ul\b[^>]*>',text[start.end():],flags=re.I)
    if not ul:
        raise ValueError("Accounts menu list not found; no changes made.")
    begin=start.end()+ul.end()
    end=re.search(r'</ul\s*>',text[begin:],flags=re.I)
    if not end:
        raise ValueError("Accounts menu closing list not found; no changes made.")
    menu_end=begin+end.start()
    menu=text[begin:menu_end]
    if "student_crud_bp.complete_details" in menu:
        return text,False
    if "student_crud_bp.complete_details" in text:
        raise ValueError("Student Complete Details exists outside Accounts; move it manually.")
    # Prefer after New Admission; otherwise insert first in this specific menu.
    anchor=re.search(r'<li\b[^>]*>\s*<a\b[^>]*master_bp\.index[^>]*>.*?</a>\s*</li>\s*\{%\s*endif\s*%\}',menu,re.S)
    position=begin+anchor.end() if anchor else begin
    return text[:position]+"\n"+ITEM+text[position:],True


def main():
    if not BASE.is_file() or not (ROOT/"student_crud.py").is_file():
        print("Run after extracting this update into the SGN_SCHOOL project folder.")
        return 1
    # Decode without stripping a possible UTF-8 BOM; preserve existing line endings.
    raw=BASE.read_bytes()
    text=raw.decode("utf-8")
    newline="\r\n" if b"\r\n" in raw else "\n"
    normalized=text.replace("\r\n","\n")
    try:
        updated,changed=patch_menu(normalized)
    except ValueError as exc:
        print(exc)
        return 1
    if not changed:
        print("Student Complete Details is already present in Accounts. Nothing changed.")
        return 0
    backup=(ROOT/".git"/"base-before-student-details.html") if (ROOT/".git").is_dir() else ROOT/"base-before-student-details.html.bak"
    if not backup.exists():
        shutil.copy2(BASE,backup)
    pending=BASE.with_suffix(".html.student-details.tmp")
    pending.write_bytes(updated.replace("\n",newline).encode("utf-8"))
    pending.replace(BASE)
    print("Updated templates/base.html: Accounts > Student Complete Details")
    print("Backup:",backup)
    return 0

if __name__=="__main__":
    sys.exit(main())
