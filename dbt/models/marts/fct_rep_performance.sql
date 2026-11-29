-- Closed-opportunity metrics per rep, keyed on the stable owner_id so two reps
-- with the same display name stay separate. Revenue and deal size count won
-- deals only; close rate is won / closed.
with closed as (
    select *
    from {{ ref('fct_opportunities') }}
    where is_closed
),

reps as (
    select
        owner_id,
        owner_name
    from {{ ref('dim_rep') }}
)

select
    coalesce(r.owner_name, max(c.owner_name))                  as owner_name,
    c.owner_id,
    count(*)                                                  as total_opps,
    sum(case when c.is_won then 1 else 0 end)                 as won_opps,
    avg(case when c.is_won then c.amount end)                 as avg_deal_size,
    avg(c.total_activities)                                   as avg_activities,
    coalesce(sum(case when c.is_won then c.amount end), 0)    as total_revenue,
    round(
        sum(case when c.is_won then 1 else 0 end) / nullif(count(*), 0) * 100, 1
    )                                                         as close_rate_pct
from closed c
left join reps r on r.owner_id = c.owner_id
group by c.owner_id, r.owner_name
having count(*) >= 3
order by won_opps desc
