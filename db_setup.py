"""Optional manual setup. No hardcoded passwords or automatic resets."""
import os
from getpass import getpass
from pymongo import MongoClient
from werkzeug.security import generate_password_hash

def main():
    username=input("New admin username: ").strip()
    if not username: return
    password=getpass("Password (9–12 characters): ")
    if not 9<=len(password)<=12 or password!=password.strip():
        print("Invalid password; no changes made.");return
    users=MongoClient(os.getenv("MONGO_URI","mongodb://localhost:27017/"))[os.getenv("SCHOOL_DB","school_db")]["users"]
    if users.find_one({"username":username}):
        print("Account already exists; unchanged.");return
    users.insert_one({"username":username,"password_hash":generate_password_hash(password),"role":"admin","school_id":os.getenv("SCHOOL_ID","SCHOOL001"),"active":True})
    print("User inserted successfully.")
if __name__=="__main__":main()
