CREATE SCHEMA shop;
CREATE TABLE shop.line (id serial PRIMARY KEY, code text NOT NULL, name text NOT NULL);
CREATE TABLE shop.ticket (id serial PRIMARY KEY, code text NOT NULL UNIQUE, line_id integer NOT NULL REFERENCES shop.line, price numeric(6, 2) NOT NULL);
INSERT INTO shop.line (code, name) VALUES ('PF', 'Porta Felice'), ('MR', 'Mare');
INSERT INTO shop.ticket (code, line_id, price) VALUES ('T-1', 1, 1.50), ('T-2', 1, 1.50), ('T-3', 2, 2.80);
