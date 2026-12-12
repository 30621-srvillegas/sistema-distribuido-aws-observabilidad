\set ON_ERROR_STOP on
\set admin_password ''
\set identidad_password ''
\set transacciones_password ''
\getenv admin_password POSTGRES_PASSWORD
\getenv identidad_password IDENTIDAD_DB_PASSWORD
\getenv transacciones_password TRANSACCIONES_DB_PASSWORD

SET log_statement = 'none';
SET log_min_error_statement = 'panic';
SET password_encryption = 'scram-sha-256';

SELECT
    :'admin_password' <> :'identidad_password'
    AND :'admin_password' <> :'transacciones_password'
    AND :'identidad_password' <> :'transacciones_password'
    AND NOT EXISTS (
        SELECT 1
        FROM unnest(ARRAY[:'admin_password', :'identidad_password', :'transacciones_password'])
            AS credentials(password)
        WHERE password ~ '^[[:space:]]*$'
           OR btrim(password) IN (
               'clave-postgres-de-ejemplo', 'clave-identidad-db-de-ejemplo',
               'clave-transacciones-db-de-ejemplo', 'REEMPLAZAR_CON_CLAVE_1',
               'REEMPLAZAR_CON_CLAVE_2', 'REEMPLAZAR_CON_CLAVE_3'
           )
    ) AS passwords_valid
\gset
\if :passwords_valid
\else
DO $$ BEGIN
    RAISE EXCEPTION 'Configure tres contraseñas PostgreSQL distintas y sin valores de ejemplo.';
END $$;
\endif

CREATE ROLE identidad_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    PASSWORD :'identidad_password';
CREATE ROLE transacciones_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    PASSWORD :'transacciones_password';
\unset admin_password
\unset identidad_password
\unset transacciones_password

CREATE DATABASE identidad_db;
CREATE DATABASE transacciones_db;

REVOKE ALL ON DATABASE postgres, template1, identidad_db, transacciones_db FROM PUBLIC;
GRANT CONNECT ON DATABASE identidad_db TO identidad_app;
GRANT CONNECT ON DATABASE transacciones_db TO transacciones_app;

\connect identidad_db
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO identidad_app;

CREATE TABLE public.usuarios (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username VARCHAR(100) NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('admin', 'cliente'))
);
GRANT SELECT, INSERT ON public.usuarios TO identidad_app;

\connect transacciones_db
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO transacciones_app;

CREATE TABLE public.transacciones (
    id UUID PRIMARY KEY,
    usuario VARCHAR(100) NOT NULL,
    monto NUMERIC(12,2) NOT NULL CHECK (monto > 0 AND monto <> 'NaN'::numeric),
    moneda VARCHAR(3) NOT NULL CHECK (moneda = 'USD'),
    fecha TIMESTAMPTZ NOT NULL
);
GRANT INSERT ON public.transacciones TO transacciones_app;
