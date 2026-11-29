-- Stage-to-stage funnel conversion from OpportunityHistory, as a cohort: of the
-- opportunities that reached a stage, the share that later moved to any stage
-- further down the funnel (skipping a stage still counts as moving on).
-- Opportunities still open in that stage are left out, since they haven't
-- moved on or dropped yet. Terminal non-funnel stages (position 99, e.g.
-- Closed Lost) are excluded.
with history as (
    select
        h.opportunity_id,
        h.entered_at,
        s.stage_name,
        s.stage_position
    from {{ ref('stg_stage_history') }} h
    inner join {{ ref('dim_stage') }} s on s.stage_name = h.stage_name
),

funnel_stages as (
    select
        stage_name,
        stage_position
    from {{ ref('dim_stage') }}
    where stage_position < 99
),

first_entry as (
    select
        opportunity_id,
        stage_name,
        stage_position,
        min(entered_at) as entered_at
    from history
    where stage_position < 99
    group by opportunity_id, stage_name, stage_position
),

moved_on as (
    select distinct
        f.opportunity_id,
        f.stage_name
    from first_entry f
    inner join history later
        on later.opportunity_id = f.opportunity_id
        and later.entered_at > f.entered_at
        and later.stage_position > f.stage_position
        and later.stage_position < 99
),

cohort as (
    select
        f.stage_name,
        f.opportunity_id,
        m.opportunity_id is not null as has_moved_on
    from first_entry f
    inner join {{ ref('stg_opportunities') }} o on o.opportunity_id = f.opportunity_id
    left join moved_on m
        on m.opportunity_id = f.opportunity_id
        and m.stage_name = f.stage_name
    where m.opportunity_id is not null
       or o.is_closed
),

reached_by_stage as (
    select
        s.stage_position,
        s.stage_name,
        count(c.opportunity_id)                     as reached_count,
        count(case when c.has_moved_on then 1 end)  as next_reached_count
    from funnel_stages s
    left join cohort c on c.stage_name = s.stage_name
    group by s.stage_position, s.stage_name
),

with_next as (
    select
        stage_position,
        stage_name,
        reached_count,
        next_reached_count,
        lead(stage_name) over (order by stage_position) as next_stage_name
    from reached_by_stage
)

select
    stage_position,
    stage_name,
    next_stage_name,
    reached_count,
    next_reached_count,
    case
        when reached_count > 0 and next_stage_name is not null
        then round(next_reached_count * 100.0 / reached_count, 1)
    end as conversion_pct
from with_next
