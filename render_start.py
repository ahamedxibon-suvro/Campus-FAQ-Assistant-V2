"""Production entry point for Render Free. Refuse missing cloud configuration."""
import os
from dotenv import load_dotenv
load_dotenv()
os.environ['CAMPUS_REQUIRE_CLOUD'] = '1'
os.environ['CAMPUS_PRODUCTION'] = '1'
from database import validate_database_config
validate_database_config()
from app import app
from admin_setup import initialize_admin
from werkzeug.security import generate_password_hash
from waitress import serve

if __name__ == '__main__':
    initialize_admin(generate_password_hash)
    # Only trust the ingress hop when running behind Render's proxy.
    proxy = dict(trusted_proxy='*', trusted_proxy_count=1,
                 trusted_proxy_headers={'x-forwarded-for','x-forwarded-proto'}) if os.getenv('RENDER') == 'true' else {}
    serve(app, host='0.0.0.0', port=int(os.getenv('PORT','10000')),
          max_request_body_size=32*1024*1024, threads=4, **proxy)
