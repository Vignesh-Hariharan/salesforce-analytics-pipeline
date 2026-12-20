-- New opportunities created per week over the trailing 12 weeks. Weeks come
-- from dim_date so a week with no new deals shows as zero instead of missing.
with weeks as (
    select distinct week_start
    from {{ ref('dim_date') }}
    where date_day >= dateadd('week', -12, {{ utc_today() }})
      and date_day <= {{ utc_today() }}
),

opportunities as (
    select
        cast(date_trunc('week', created_date) as date) as week_start,
        count(*)                                       as new_opportunities
    from {{ ref('fct_opportunities') }}
    where created_date is not null
      and created_date >= dateadd('week', -12, {{ utc_today() }})
    group by cast(date_trunc('week', created_date) as date)
)

select
    w.week_start,
    coalesce(o.new_opportunities, 0) as new_opportunities
from weeks w
left join opportunities o on o.week_start = w.week_start
order by w.week_start
