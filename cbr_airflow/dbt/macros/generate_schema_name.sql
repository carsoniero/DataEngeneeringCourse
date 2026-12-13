{# Используем имя схемы из конфигурации модели как есть (cbr_stg, cbr_dwh), без префикса target.schema #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
