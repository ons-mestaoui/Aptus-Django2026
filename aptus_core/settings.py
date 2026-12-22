import mimetypes
from pathlib import Path

# On Windows, Python reads .js as text/plain from the registry; ES module scripts
# (static/js/market_hologram.js) are refused unless the server says text/javascript.
mimetypes.add_type('text/javascript', '.js', True)

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = 'django-insecure-aptus-secret-key-development-mode-2026'

DEBUG = True

ALLOWED_HOSTS = ['*']

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Aptus modular apps
    'accounts',
    'jobs',
    'cv_studio',
    'training',
    'market',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'accounts.middleware.IdleTimeoutMiddleware',
    # 'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'aptus_core.urls'
X_FRAME_OPTIONS = 'SAMEORIGIN'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'accounts.auth_helpers.auth_context',
                'training.context_processors.formation_notifications',
            ],
        },
    },
]

WSGI_APPLICATION = 'aptus_core.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

# Activation systématique des clés étrangères sur SQLite (PRAGMA foreign_keys = ON)
from django.db.backends.signals import connection_created
from django.dispatch import receiver

@receiver(connection_created)
def enable_sqlite_foreign_keys(sender, connection, **kwargs):
    """Active le respect des contraintes de clés étrangères sur SQLite."""
    if connection.vendor == 'sqlite':
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA foreign_keys = ON;')

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = 'fr-fr'

TIME_ZONE = 'Europe/Paris'

USE_I18N = True

USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# ── Authentification avancée (module utilisateur) ──
import os

def _load_env_file(path):
    """Charge BASE_DIR/.env (KEY=VALUE) sans écraser les variables déjà définies."""
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"\''))

_load_env_file(BASE_DIR / '.env')
_load_env_file(BASE_DIR / 'training' / '.env')

# Public https base of the dev server for the phone AR QR code (VS Code port forwarding...); optional
AR_PUBLIC_URL = os.environ.get('AR_PUBLIC_URL', '').rstrip('/')

SESSION_COOKIE_AGE = 60 * 60 * 24 * 14   # "Se souvenir de moi" : 14 jours
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_IDLE_TIMEOUT = int(os.environ.get('SESSION_IDLE_TIMEOUT', 30 * 60))  # inactivité max (s)

# Email : SMTP si EMAIL_HOST est défini, sinon affichage console (dev)
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_BACKEND = ('django.core.mail.backends.smtp.EmailBackend' if EMAIL_HOST
                 else 'django.core.mail.backends.console.EmailBackend')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'Aptus <noreply@aptus.tn>')

# OAuth (Google / GitHub)
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '')
GOOGLE_CLIENT_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET', '')
GITHUB_CLIENT_ID = os.environ.get('GITHUB_CLIENT_ID', '')
GITHUB_CLIENT_SECRET = os.environ.get('GITHUB_CLIENT_SECRET', '')

# Groq AI (3-key rotation / fallback on rate limit)
GROQ_API_KEYS = [
    k for k in [
        os.environ.get('GROQ_API_KEY_1', '').strip(),
        os.environ.get('GROQ_API_KEY_2', '').strip(),
        os.environ.get('GROQ_API_KEY_3', '').strip(),
        os.environ.get('GROQ_API_KEY', '').strip(),
    ] if k
]
GROQ_MODEL = os.environ.get('GROQ_MODEL', 'llama-3.3-70b-versatile')
