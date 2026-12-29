CREATE TABLE products (
    id integer PRIMARY KEY,
    name text NOT NULL,
    price_cents integer NOT NULL CHECK (price_cents > 0)
);

CREATE TABLE orders (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id integer NOT NULL,
    quantity integer NOT NULL CHECK (quantity > 0),
    unit_price_cents integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO products (id, name, price_cents) VALUES
    (1, 'Mug', 900),
    (2, 'Notebook', 650),
    (3, 'Desk lamp', 3400),
    (4, 'Backpack', 5900),
    (5, 'Water bottle', 1800);

-- Older orders, so the table has a realistic size. The reference is added last: that is faster.
INSERT INTO orders (product_id, quantity, unit_price_cents, created_at)
SELECT p.id, 1 + n % 3, p.price_cents, now() - n * interval '1 minute'
FROM generate_series(1, 1000000) AS n JOIN products p ON p.id = 1 + n % 5;

ALTER TABLE orders ADD FOREIGN KEY (product_id) REFERENCES products (id);
ANALYZE;

-- Tell the services when somebody changes a price by hand.
CREATE FUNCTION tell_price_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('price_changes',
        format('%s, from %s to %s cents', NEW.name, OLD.price_cents, NEW.price_cents));
    RETURN NEW;
END $$;
CREATE TRIGGER price_change AFTER UPDATE OF price_cents ON products
    FOR EACH ROW EXECUTE FUNCTION tell_price_change();
