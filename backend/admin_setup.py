"""Set the default organisation admin password interactively; no password in argv.

Run: docker compose exec hermes python -m backend.admin_setup
Only affects the configured data directory. Existing password reset requires confirmation.
"""
import getpass
from . import auth, db


def main():
    db.init_db()
    conn = db.get_conn()
    row = conn.execute('SELECT password_hash FROM user WHERE id=?', (db.DEFAULT_USER_ID,)).fetchone()
    if row['password_hash'] and input('Reset existing owner password? Type RESET: ') != 'RESET':
        raise SystemExit('Cancelled')
    password = getpass.getpass('New owner password (at least 12 characters): ')
    if len(password) < 12 or password != getpass.getpass('Confirm password: '):
        raise SystemExit('Password too short or confirmation mismatch')
    with conn:
        conn.execute('UPDATE user SET password_hash=? WHERE id=?', (auth.hash_password(password), db.DEFAULT_USER_ID))
    print('Owner password saved. Sign in with organisation fenghuang-tech and user owner.')


if __name__ == '__main__':
    main()
