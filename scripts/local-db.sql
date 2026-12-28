-- Local and CI databases only; run once by a superuser on a new server.
-- In production the host provides the owner role, and passwords are set by hand.

-- pgvector needs a superuser, so it goes into the template every new database is copied from.
\connect template1
CREATE EXTENSION vector;
\connect postgres

CREATE ROLE migrator LOGIN CREATEDB CREATEROLE PASSWORD 'migrator';
-- Created by migrator, so that migrations may change these two roles.
SET ROLE migrator;
CREATE ROLE api LOGIN PASSWORD 'api';
CREATE ROLE web LOGIN PASSWORD 'web';
CREATE DATABASE casedesk;
