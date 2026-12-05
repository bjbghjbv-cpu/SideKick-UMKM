-- F5: a stored 7-day forecast is anchored on the business-local day it was made for (T+1..T+7).
-- The same data on another day is a new forecast; the table stays append-only (no UPDATE). Additive.
ALTER TABLE sales_forecasts ADD COLUMN anchor_on date;
UPDATE sales_forecasts SET anchor_on = cutoff;   -- older rows were anchored on the data cut-off
ALTER TABLE sales_forecasts ALTER COLUMN anchor_on SET NOT NULL;
DROP INDEX sales_forecasts_same;
CREATE UNIQUE INDEX sales_forecasts_same ON sales_forecasts
    (product_id, coalesce(product_variant_id, '00000000-0000-0000-0000-000000000000'::uuid), cutoff, horizon, data_revision, anchor_on);
