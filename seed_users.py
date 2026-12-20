"""Optional local seeding; never run automatically or reset existing users."""
import os
from getpass import getpass
from pymongo import MongoClient
from werkzeug.security import generate_password_hash

def main():
    client=MongoClient(os.getenv("MONGO_URI","mongodb://localhost:27017/"))
    users=client[os.getenv("SCHOOL_DB","school_db")]["users"]
    for username,role in (("admin2","admin"),("teacher1","teacher")):
        if users.find_one({"username":username}):
            print(f"'{username}' already exists; unchanged.");continue
        password=getpass(f"Set password for {username} (9–12 characters; blank to skip): ")
        if not password:continue
        if not 9<=len(password)<=12 or password!=password.strip():
            print("Invalid password length; account not created.");continue
        users.insert_one({"username":username,"password_hash":generate_password_hash(password),"role":role,"school_id":os.getenv("SCHOOL_ID","SCHOOL001"),"active":True})
        print(f"'{username}' created.")
if __name__=="__main__":main()
