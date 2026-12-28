# adk_agent_app_suggeritore/tools/suggeritore_agent_bq_soste_tools.py
import json
from google.adk.tools import FunctionTool
from google.cloud import bigquery
from ..config import BIGQUERY_DATASET, BIGQUERY_TABLE, PROJECT_ID, logger

FULL_TABLE_PATH = f"{PROJECT_ID}.{BIGQUERY_DATASET}.{BIGQUERY_TABLE}"


try:
    bq_client = bigquery.Client(project=PROJECT_ID)
    logger.info(f"BigQuery client initialized for project: {PROJECT_ID}")
except Exception as e:
    logger.error(f"Failed to initialize BigQuery client: {e}")
    bq_client = None


def find_soste_by_fuel_and_location(
    latitude: float,
    longitude: float,
    fuel_type: str = None,
    radius_meters: int = 150000,  # 150km for sparse mock data
    limit: int = 5,
) -> str:
    """
    Queries BigQuery for highway service areas and restaurants within a search radius.
    Includes full execution logging for debugging.
    """
    logger.info("=" * 60)
    logger.info("TOOL CALLED: find_soste_by_fuel_and_location")
    logger.info(f"  -> Raw Input Latitude: {latitude} (type: {type(latitude)})")
    logger.info(f"  -> Raw Input Longitude: {longitude} (type: {type(longitude)})")
    logger.info(f"  -> Raw Input Fuel Type: {fuel_type} (type: {type(fuel_type)})")
    logger.info(f"  -> Raw Input Radius (m): {radius_meters}")
    logger.info(f"  -> Raw Input Limit: {limit}")

    if bq_client is None:
        err_msg = "BigQuery client is not initialized."
        logger.error(err_msg)
        return json.dumps({"error": err_msg})

    try:
        # Validate coordinates
        if latitude is None or longitude is None:
            err_msg = f"Invalid coordinates received: lat={latitude}, lon={longitude}"
            logger.error(err_msg)
            return json.dumps({"error": err_msg})

        lat_float = float(latitude)
        lon_float = float(longitude)
        safe_radius = max(100, min(int(radius_meters), 500000))
        safe_limit = max(1, min(int(limit), 20))

        # Parameterized base clause
        where_clauses = [
            "ST_DWITHIN(coordinates, ST_GEOGPOINT(@lon, @lat), @radius_meters)"
        ]
        query_params = [
            bigquery.ScalarQueryParameter("lon", "FLOAT64", lon_float),
            bigquery.ScalarQueryParameter("lat", "FLOAT64", lat_float),
            bigquery.ScalarQueryParameter("radius_meters", "INT64", safe_radius),
            bigquery.ScalarQueryParameter("limit", "INT64", safe_limit),
        ]

        # Fuel filtering via bound ScalarQueryParameter
        if fuel_type and isinstance(fuel_type, str) and fuel_type.strip():
            clean_fuel = fuel_type.upper().strip()
            fuel_mapping = {
                "GASOLINE": "GASOLINE",
                "BENZINA": "GASOLINE",
                "PETROL": "GASOLINE",
                "DIESEL": "DIESEL",
                "GASOLIO": "DIESEL",
                "LPG": "LPG",
                "GPL": "LPG",
                "METHANE": "METHANE",
                "METANO": "METHANE",
                "ELECTRIC": "ELECTRIC_FAST",
                "EV": "ELECTRIC_FAST",
                "ELECTRIC_FAST": "ELECTRIC_FAST",
                "ELECTRIC_ULTRAFAST": "ELECTRIC_ULTRAFAST",
                "ELECTRIC_STANDARD": "ELECTRIC_STANDARD",
            }
            mapped_fuel = fuel_mapping.get(clean_fuel, clean_fuel)
            logger.info(f"  -> Mapped fuel_type '{fuel_type}' to '{mapped_fuel}'")
            where_clauses.append("@fuel_type IN UNNEST(fuel_types)")
            query_params.append(
                bigquery.ScalarQueryParameter("fuel_type", "STRING", mapped_fuel)
            )

        where_str = " AND ".join(where_clauses)

        query = f"""
            SELECT 
                stop_name,
                fuel_types,
                services,
                phone,
                ST_Y(coordinates) AS latitude,
                ST_X(coordinates) AS longitude,
                ROUND(ST_DISTANCE(coordinates, ST_GEOGPOINT(@lon, @lat))) AS distance_meters
            FROM 
                `{FULL_TABLE_PATH}`
            WHERE 
                {where_str}
            ORDER BY 
                distance_meters ASC
            LIMIT @limit;
        """

        logger.info("EXECUTING PRIMARY PARAMETERIZED BIGQUERY SQL:")
        logger.info(query)

        job_config = bigquery.QueryJobConfig(query_parameters=query_params)
        query_job = bq_client.query(query, job_config=job_config)
        results = [dict(row) for row in query_job.result()]

        logger.info(f"PRIMARY QUERY EXECUTED SUCCESSFULLY. Rows returned: {len(results)}")

        # FALLBACK 1: If primary query returned 0 rows and fuel_type was used, retry without fuel_type
        if not results and fuel_type:
            logger.warning(
                "Primary query returned 0 rows. Attempting FALLBACK QUERY (ignoring fuel_type filter)..."
            )
            fallback_query = f"""
                SELECT 
                    stop_name,
                    fuel_types,
                    services,
                    phone,
                    ST_Y(coordinates) AS latitude,
                    ST_X(coordinates) AS longitude,
                    ROUND(ST_DISTANCE(coordinates, ST_GEOGPOINT(@lon, @lat))) AS distance_meters
                FROM 
                    `{FULL_TABLE_PATH}`
                WHERE 
                    ST_DWITHIN(coordinates, ST_GEOGPOINT(@lon, @lat), @radius_meters)
                ORDER BY 
                    distance_meters ASC
                LIMIT @limit;
            """
            fallback_config = bigquery.QueryJobConfig(
                query_parameters=[
                    p for p in query_params if p.name != "fuel_type"
                ]
            )
            logger.info("EXECUTING FALLBACK PARAMETERIZED BIGQUERY SQL:")
            logger.info(fallback_query)

            fallback_job = bq_client.query(fallback_query, job_config=fallback_config)
            results = [dict(row) for row in fallback_job.result()]
            logger.info(f"FALLBACK QUERY EXECUTED. Rows returned: {len(results)}")

        # FALLBACK 2: If still 0 rows, query the whole table to check if table is empty or has data
        if not results:
            logger.warning("Query returned 0 rows even with fallback. Checking table row count...")
            count_query = f"SELECT COUNT(*) as total_rows FROM `{FULL_TABLE_PATH}`"
            count_job = bq_client.query(count_query)
            count_res = list(count_job.result())
            total = count_res[0]["total_rows"] if count_res else 0
            logger.warning(f"Table `{FULL_TABLE_PATH}` total row count is: {total}")

            if total == 0:
                err_msg = f"Table `{FULL_TABLE_PATH}` is completely empty! Please run the seed script."
                logger.error(err_msg)
                return json.dumps({"error": err_msg})

            return json.dumps(
                {
                    "warning": f"No stops found within {radius_meters/1000}km of coordinates ({lat_float}, {lon_float})."
                }
            )

        # Log found results
        for idx, row in enumerate(results, 1):
            logger.info(
                f"  Result #{idx}: {row.get('stop_name')} - Distance: {row.get('distance_meters')}m"
            )

        logger.info("=" * 60)
        return json.dumps(results, ensure_ascii=False)

    except Exception as e:
        logger.error(f"EXCEPTION IN SOSTE_TOOLS: {str(e)}", exc_info=True)
        return json.dumps({"error": f"BigQuery Execution Exception: {str(e)}"})


soste_search_tool = FunctionTool(find_soste_by_fuel_and_location)