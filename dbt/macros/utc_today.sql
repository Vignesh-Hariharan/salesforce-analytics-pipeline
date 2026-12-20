{#- Today's date in UTC. Salesforce timestamps are loaded as UTC, so comparing
    them with current_date (which follows the session time zone) would make
    records created late in the day look like they come from tomorrow. -#}
{% macro utc_today() -%}
    cast(convert_timezone('UTC', current_timestamp()) as date)
{%- endmacro %}
