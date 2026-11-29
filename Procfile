web: python manage.py migrate && python manage.py collectstatic --noinput && gunicorn core.wsgi --workers 2 --timeout 60 --log-file -
