\getenv app_password SENTRY_DB_PASSWORD
CREATE ROLE eve_sentry LOGIN PASSWORD :'app_password';
ALTER DATABASE eve_sentry OWNER TO eve_sentry;
