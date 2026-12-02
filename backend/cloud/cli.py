import argparse
import getpass
import os

from backend.cloud.settings import Settings
from backend.cloud.database import Database
from backend.cloud.auth import Auth,email,password_hash


def main():
    parser=argparse.ArgumentParser(description='Administración inicial de Stratix Cloud')
    sub=parser.add_subparsers(dest='command',required=True)
    create=sub.add_parser('create-admin');create.add_argument('--email',required=True);create.add_argument('--name',default='Admin')
    reset=sub.add_parser('reset-password');reset.add_argument('--email',required=True)
    sub.add_parser('check')
    args=parser.parse_args();settings=Settings.from_env();db=Database(settings.database_url);db.initialize()
    if args.command=='create-admin':
        password=os.getenv('STRATIX_BOOTSTRAP_PASSWORD') or getpass.getpass('Contraseña inicial (mínimo 12 caracteres): ')
        Auth(db,settings).create_user(args.email,args.name,password,'admin',False)
        print('Administrador creado. No se imprimió ni almacenó la contraseña en texto plano.')
    elif args.command=='reset-password':
        address=email(args.email)
        with db.connect() as conn:
            target=conn.execute('SELECT id FROM users WHERE email=?',(address,)).fetchone()
        if not target:parser.error('Usuario no encontrado.')
        password=getpass.getpass('Nueva contraseña temporal (mínimo 12 caracteres): ')
        if password!=getpass.getpass('Repetir contraseña temporal: '):parser.error('Las contraseñas no coinciden.')
        encoded=password_hash(password)
        with db.connect(write=True) as conn:
            conn.execute('UPDATE users SET password_hash=?,must_change_password=1 WHERE id=?',(encoded,target['id']))
            conn.execute('DELETE FROM sessions WHERE user_id=?',(target['id'],))
            db.audit(conn,'server-cli','password.reset',target['id'])
        print('Contraseña temporal actualizada; sesiones revocadas. Deberá cambiarse al entrar.')
    else:
        with db.connect() as conn:
            users=conn.execute("SELECT COUNT(*) AS n FROM users WHERE active=1 AND role='admin'").fetchone()['n']
            workers=conn.execute('SELECT COUNT(*) AS n FROM workers').fetchone()['n']
        print(dict(database='ok',active_admins=users,known_workers=workers,broker_execution=False))


if __name__=='__main__':main()
