CREATE DATABASE IF NOT EXISTS taxi;

CREATE TABLE IF NOT EXISTS taxi.users (
    id UInt64,
    name String,
    second_name String,
    count_trips UInt32,
    rating Float32,
    phone_number String,
    gender LowCardinality(String)
) ENGINE = ReplacingMergeTree
ORDER BY id;

CREATE TABLE IF NOT EXISTS taxi.taxists (
    id UInt64,
    name String,
    second_name String,
    phone_number String,
    gender LowCardinality(String),
    rating Float32,
    license_number String,
    car_model String,
    car_number String,
    experience UInt16
) ENGINE = ReplacingMergeTree
ORDER BY id;

CREATE TABLE IF NOT EXISTS taxi.tarifs (
    id UInt64,
    name LowCardinality(String),
    base_cost Float64,
    cost_per_km Float64,
    description String
) ENGINE = ReplacingMergeTree
ORDER BY id;

CREATE TABLE IF NOT EXISTS taxi.weather (
    id UInt64,
    weather LowCardinality(String)
) ENGINE = ReplacingMergeTree
ORDER BY id;

CREATE TABLE IF NOT EXISTS taxi.dim_date (
    id UInt32,
    date_value Date,
    day UInt8,
    month UInt8,
    year UInt16,
    day_of_week LowCardinality(String),
    week UInt8,
    quarter UInt8
) ENGINE = ReplacingMergeTree
ORDER BY id;

CREATE TABLE IF NOT EXISTS taxi.dim_time (
    id UInt32,
    hour UInt8,
    minute UInt8,
    part_of_day LowCardinality(String)
) ENGINE = ReplacingMergeTree
ORDER BY id;

CREATE TABLE IF NOT EXISTS taxi.trips (
    id UInt64,
    user_id UInt64,
    taxist_id UInt64,
    tarif_id UInt64,
    weather_id UInt64,
    date_start_id UInt32,
    time_start_id UInt32,
    date_end_id UInt32,
    time_end_id UInt32,
    start_latitude Float64,
    start_longitude Float64,
    end_latitude Float64,
    end_longitude Float64,
    intermediate_points Array(Tuple(Float64, Float64)),
    datetime_start DateTime64(3, 'UTC'),
    datetime_end DateTime64(3, 'UTC'),
    child_seat UInt8,
    pets UInt8,
    rating Float32,
    cost Float64,
    distance_km Float64,
    travel_time_seconds UInt32,
    taxist_count UInt32,
    is_anomaly UInt8,
    weather_category LowCardinality(String),
    tarif_name LowCardinality(String)
) ENGINE = MergeTree
PARTITION BY toYYYYMM(datetime_start)
ORDER BY (datetime_start, id);

CREATE TABLE IF NOT EXISTS taxi.trips_by_hour (
    hour_start UInt8,
    part_of_day LowCardinality(String),
    count_trip AggregateFunction(count),
    avg_travel_time AggregateFunction(avg, UInt32),
    avg_count_taxist AggregateFunction(avg, UInt32),
    average_cost AggregateFunction(avg, Float64)
) ENGINE = AggregatingMergeTree
ORDER BY (hour_start, part_of_day);

CREATE TABLE IF NOT EXISTS taxi.trips_by_weekday (
    day_of_week LowCardinality(String),
    part_of_week LowCardinality(String),
    count_trip AggregateFunction(count),
    avg_travel_time AggregateFunction(avg, UInt32),
    average_cost AggregateFunction(avg, Float64)
) ENGINE = AggregatingMergeTree
ORDER BY (day_of_week, part_of_week);

CREATE TABLE IF NOT EXISTS taxi.trips_by_weather (
    weather LowCardinality(String),
    count_trip AggregateFunction(count),
    avg_travel_time AggregateFunction(avg, UInt32),
    avg_count_taxist AggregateFunction(avg, UInt32),
    average_cost AggregateFunction(avg, Float64)
) ENGINE = AggregatingMergeTree
ORDER BY weather;

CREATE TABLE IF NOT EXISTS taxi.trips_by_tarif (
    tarif LowCardinality(String),
    count_trip AggregateFunction(count),
    avg_travel_time AggregateFunction(avg, UInt32),
    average_cost AggregateFunction(avg, Float64),
    avg_count_taxist AggregateFunction(avg, UInt32)
) ENGINE = AggregatingMergeTree
ORDER BY tarif;

CREATE MATERIALIZED VIEW IF NOT EXISTS taxi.trips_by_hour_mv
TO taxi.trips_by_hour AS
SELECT
    toHour(datetime_start) AS hour_start,
    multiIf(
        toHour(datetime_start) < 6, 'ночь',
        toHour(datetime_start) < 12, 'утро',
        toHour(datetime_start) < 18, 'день',
        'вечер'
    ) AS part_of_day,
    countState() AS count_trip,
    avgState(travel_time_seconds) AS avg_travel_time,
    avgState(taxist_count) AS avg_count_taxist,
    avgState(cost) AS average_cost
FROM taxi.trips
GROUP BY hour_start, part_of_day;

CREATE MATERIALIZED VIEW IF NOT EXISTS taxi.trips_by_weekday_mv
TO taxi.trips_by_weekday AS
SELECT
    arrayElement(
        ['понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье'],
        toDayOfWeek(datetime_start)
    ) AS day_of_week,
    multiIf(toDayOfWeek(datetime_start) >= 6, 'выходные', 'будни') AS part_of_week,
    countState() AS count_trip,
    avgState(travel_time_seconds) AS avg_travel_time,
    avgState(cost) AS average_cost
FROM taxi.trips
GROUP BY day_of_week, part_of_week;

CREATE MATERIALIZED VIEW IF NOT EXISTS taxi.trips_by_weather_mv
TO taxi.trips_by_weather AS
SELECT
    weather_category AS weather,
    countState() AS count_trip,
    avgState(travel_time_seconds) AS avg_travel_time,
    avgState(taxist_count) AS avg_count_taxist,
    avgState(cost) AS average_cost
FROM taxi.trips
GROUP BY weather_category;

CREATE MATERIALIZED VIEW IF NOT EXISTS taxi.trips_by_tarif_mv
TO taxi.trips_by_tarif AS
SELECT
    tarif_name AS tarif,
    countState() AS count_trip,
    avgState(travel_time_seconds) AS avg_travel_time,
    avgState(cost) AS average_cost,
    avgState(taxist_count) AS avg_count_taxist
FROM taxi.trips
GROUP BY tarif_name;
