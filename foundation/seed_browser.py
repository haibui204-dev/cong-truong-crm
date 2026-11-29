"""Create a new synthetic preview schema. No reset or real-data import."""
from argparse import ArgumentParser
from contextlib import closing
import os
from secrets import token_bytes, token_urlsafe
from uuid import uuid4

from psycopg import sql

from .browser_app import App, password_verifier
from .migrate import apply


def seed(db, schema):
    fixtures = []
    with db.transaction():
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        apply(db)
        for project_name, users in (
            ("Công trường A · Mẫu", [("site-a","Hiện trường A","member"), ("manager-a","Quản lý A","manager")]),
            ("Công trường B · Mẫu", [("site-b","Hiện trường B","member")]),
        ):
            ws, project = uuid4(), uuid4()
            db.execute("INSERT INTO workspaces VALUES (%s)",(ws,))
            db.execute("INSERT INTO projects VALUES (%s,%s,%s)",(ws,project,project_name))
            for login,name,role in users:
                aid, password, salt = uuid4(), token_urlsafe(18), token_bytes(16)
                db.execute("INSERT INTO accounts VALUES (%s)",(aid,))
                db.execute("INSERT INTO project_members VALUES (%s,%s,%s,%s)",(ws,project,aid,role))
                db.execute("INSERT INTO sandbox_credentials (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)",
                           (aid,login,name,salt,password_verifier(password,salt)))
                fixtures.append({"login":login,"password":password,"account":aid,"project":project,"workspace":ws})
    return fixtures


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--schema",required=True)
    opts=parser.parse_args()
    if not opts.schema.startswith("crm_sandbox_"):
        parser.error("Choose a new crm_sandbox_* schema")
    app=App(os.environ["CRM_SANDBOX_DSN"], opts.schema,"http://127.0.0.1:8765",token_bytes(32))
    with closing(app.connect()) as db:
        rows=seed(db,opts.schema)
    print("Use the following randomly generated local-only test credentials. Do not commit them.")
    for row in rows:
        print(row["login"],row["password"])


if __name__=="__main__":
    main()
