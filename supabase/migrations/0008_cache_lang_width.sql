-- Detected language is one of en / bn / banglish (8 chars). The cache table
-- inherited a VARCHAR(5) from the UI language columns, so every Banglish answer
-- failed to cache with StringDataRightTruncationError.
ALTER TABLE query_cache
    ALTER COLUMN lang TYPE VARCHAR(10);
