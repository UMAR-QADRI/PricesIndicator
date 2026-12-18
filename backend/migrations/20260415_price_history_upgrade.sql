-- Upgrade
ALTER TABLE products ADD COLUMN IF NOT EXISTS previous_price NUMERIC(14,2);

ALTER TABLE product_price_history ADD COLUMN IF NOT EXISTS old_price NUMERIC(14,2);
ALTER TABLE product_price_history ADD COLUMN IF NOT EXISTS new_price NUMERIC(14,2);
ALTER TABLE product_price_history ADD COLUMN IF NOT EXISTS recorded_at TIMESTAMP WITH TIME ZONE DEFAULT NOW();
ALTER TABLE product_price_history ADD COLUMN IF NOT EXISTS scraper_name VARCHAR(100);

UPDATE product_price_history
SET old_price = COALESCE(old_price, original_price),
    new_price = COALESCE(new_price, current_price),
    recorded_at = COALESCE(recorded_at, observed_at)
WHERE old_price IS NULL OR new_price IS NULL OR recorded_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_product_price_history_recorded_at
ON product_price_history (recorded_at);

-- Downgrade (destructive; only use when rolling back this schema intentionally)
DROP INDEX IF EXISTS ix_product_price_history_recorded_at;

ALTER TABLE product_price_history DROP COLUMN IF EXISTS scraper_name;
ALTER TABLE product_price_history DROP COLUMN IF EXISTS recorded_at;
ALTER TABLE product_price_history DROP COLUMN IF EXISTS new_price;
ALTER TABLE product_price_history DROP COLUMN IF EXISTS old_price;

ALTER TABLE products DROP COLUMN IF EXISTS previous_price;
