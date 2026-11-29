-- Average days an opportunity spends in each stage. OpportunityHistory also
-- writes a row when Amount, Probability or Close Date changes, so repeat rows
-- for the same stage are collapsed first: a stint starts at the first row for
-- a stage and ends when the stage actually changes. Only completed stints count,
-- so the stage an opportunity is still in, and its final closed stage, don't
-- add time up to today.
with history as (
    select
        history_id,
        opportunity_id,
        stage_name,
        entered_at,
        lag(stage_name) over (
            partition by opportunity_id
            order by entered_at, history_id
        ) as previous_stage_name
    from {{ ref('stg_stage_history') }}
),

stage_changes as (
    select
        opportunity_id,
        stage_name,
        entered_at,
        lead(entered_at) over (
            partition by opportunity_id
            order by entered_at, history_id
        ) as left_at
    from history
    where previous_stage_name is null
       or previous_stage_name != stage_name
)

select
    stage_name,
    avg(datediff('day', entered_at, left_at)) as avg_days_in_stage
from stage_changes
where left_at is not null
group by stage_name
