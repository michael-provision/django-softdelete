import os

BASE_DIR = os.path.dirname(__file__)

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': 'my_db',
    },
    'other': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': 'my_other_db',
    },
}

if os.environ.get('SOFTDELETE_TEST_POSTGRES'):
    for alias, name in (('default', 'softdelete'), ('other', 'softdelete_other')):
        DATABASES[alias] = {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': name + os.environ.get('SOFTDELETE_TEST_SUFFIX', ''),
            'HOST': os.environ.get('PGHOST', 'localhost'),
            'PORT': os.environ.get('PGPORT', '5432'),
            'USER': os.environ.get('PGUSER', 'postgres'),
            'PASSWORD': os.environ.get('PGPASSWORD', ''),
        }

    # The test app has no migrations, and Django creates such apps first, before
    # the content type table that their foreign keys need.
    MIGRATION_MODULES = {
        app: None for app in ('softdelete', 'auth', 'contenttypes', 'sessions', 'admin')
    }

INSTALLED_APPS = [
    'softdelete',
    'softdelete.test_softdelete_app',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.admin',
    'django.contrib.messages',
]

MIDDLEWARE = [
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
]

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'APP_DIRS': True,
        'OPTIONS': {
            'debug': True,
            'context_processors': (
                'django.contrib.messages.context_processors.messages',
                'django.contrib.auth.context_processors.auth',
                'django.template.context_processors.request',
            ),
        },
    },
]

ROOT_URLCONF = 'softdelete.tests.urls'
SECRET_KEY = "dummy"
USE_TZ = True
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
