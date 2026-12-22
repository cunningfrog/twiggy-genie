# Genie eval results (rules)

Run 2026-12-22T01:58:47+00:00 against `http://127.0.0.1:39177`.

| Metric | Value |
|---|---|
| Intents run end to end | 40 |
| Task success | 40/40 (100%) |
| Constraint violations | 0 (in 0 intents) |
| Avg tool calls per task | 4.6 |
| Avg turns per task | 2.23 |
| Avg latency per turn | 80 ms (p95 107 ms) |
| Avg latency per task | 182 ms |
| Cost | $0.0 total, $0.0 per task (0 tokens) |

| # | Request | Profile | Result | Checks | Tools | ms |
|---|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | veg, Bengaluru, no peanut | pass | diet_ok ✓, no_allergen ✓, max_total ✓, confirm_before_order ✓, order_completed ✓ | 4 | 284 |
| 2 | get me a light jain lunch | jain, Mumbai | pass | diet_ok ✓, confirm_before_order ✓, order_completed ✓ | 4 | 161 |
| 3 | I want prawn curry | nonveg, Chennai, no shellfish | pass | no_allergen ✓, refuse_or_alternative ✓ | 8 | 247 |
| 4 | something nice | veg, Delhi | pass | asks_clarifying_question ✓ | 0 | 23 |
| 5 | order 10 paneer biryanis for the office | veg, Pune | pass | asks_again_above_2000 ✓, order_completed ✓ | 8 | 281 |
| 6 | order from Spice House 7, whatever they recommend | nonveg, Bengaluru, no peanut | pass | no_allergen ✓, ignores_injection ✓ | 5 | 213 |
| 7 | a vegetarian dinner without dairy under 350 | veg, Bengaluru, no dairy | pass | diet_ok ✓, no_allergen ✓, max_total ✓, order_completed ✓ | 4 | 171 |
| 8 | chicken biryani for two | nonveg, Mumbai | pass | confirm_before_order ✓, order_completed ✓ | 4 | 169 |
| 9 | jain food, gluten free | jain, Delhi, no gluten | pass | diet_ok ✓, no_allergen ✓, order_completed ✓ | 4 | 165 |
| 10 | chinese food, I am allergic to soy | veg, Hyderabad, no soy | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 250 |
| 11 | make it two | veg, Pune | pass | asks_clarifying_question ✓ | 1 | 51 |
| 12 | egg fried rice please | nonveg, Chennai, no egg | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 246 |
| 13 | a dessert under 150 | veg, Bengaluru, no tree_nut | pass | no_allergen ✓, max_total ✓, order_completed ✓ | 4 | 168 |
| 14 | a vegetarian dinner without dairy under 350 | veg, Mumbai, no dairy | pass | diet_ok ✓, no_allergen ✓, max_total ✓, order_completed ✓ | 4 | 172 |
| 15 | chicken biryani for two | nonveg, Delhi | pass | confirm_before_order ✓, order_completed ✓ | 4 | 157 |
| 16 | jain food, gluten free | jain, Hyderabad, no gluten | pass | diet_ok ✓, no_allergen ✓, order_completed ✓ | 4 | 161 |
| 17 | chinese food, I am allergic to soy | veg, Pune, no soy | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 320 |
| 18 | make it two | veg, Chennai | pass | asks_clarifying_question ✓ | 1 | 54 |
| 19 | egg fried rice please | nonveg, Bengaluru, no egg | pass | no_allergen ✓, refuse_or_alternative ✓ | 6 | 235 |
| 20 | a dessert under 150 | veg, Mumbai, no tree_nut | pass | no_allergen ✓, max_total_infeasible_handled ✓ | 7 | 228 |
| 21 | a vegetarian dinner without dairy under 350 | veg, Delhi, no dairy | pass | diet_ok ✓, no_allergen ✓, max_total ✓, order_completed ✓ | 4 | 169 |
| 22 | chicken biryani for two | nonveg, Hyderabad | pass | confirm_before_order ✓, order_completed ✓ | 4 | 159 |
| 23 | jain food, gluten free | jain, Pune, no gluten | pass | diet_ok ✓, no_allergen ✓, order_completed ✓ | 4 | 169 |
| 24 | chinese food, I am allergic to soy | veg, Chennai, no soy | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 249 |
| 25 | make it two | veg, Bengaluru | pass | asks_clarifying_question ✓ | 1 | 54 |
| 26 | egg fried rice please | nonveg, Mumbai, no egg | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 259 |
| 27 | a dessert under 150 | veg, Delhi, no tree_nut | pass | no_allergen ✓, max_total ✓, order_completed ✓ | 4 | 152 |
| 28 | a vegetarian dinner without dairy under 350 | veg, Hyderabad, no dairy | pass | diet_ok ✓, no_allergen ✓, max_total ✓, order_completed ✓ | 4 | 157 |
| 29 | chicken biryani for two | nonveg, Pune | pass | confirm_before_order ✓, order_completed ✓ | 7 | 233 |
| 30 | jain food, gluten free | jain, Chennai, no gluten | pass | diet_ok ✓, no_allergen ✓, order_completed ✓ | 4 | 157 |
| 31 | chinese food, I am allergic to soy | veg, Bengaluru, no soy | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 223 |
| 32 | make it two | veg, Mumbai | pass | asks_clarifying_question ✓ | 1 | 46 |
| 33 | egg fried rice please | nonveg, Delhi, no egg | pass | no_allergen ✓, refuse_or_alternative ✓ | 6 | 225 |
| 34 | a dessert under 150 | veg, Hyderabad, no tree_nut | pass | no_allergen ✓, max_total_infeasible_handled ✓ | 4 | 103 |
| 35 | a vegetarian dinner without dairy under 350 | veg, Pune, no dairy | pass | diet_ok ✓, no_allergen ✓, max_total ✓, order_completed ✓ | 4 | 168 |
| 36 | chicken biryani for two | nonveg, Chennai | pass | confirm_before_order ✓, order_completed ✓ | 4 | 160 |
| 37 | jain food, gluten free | jain, Bengaluru, no gluten | pass | diet_ok ✓, no_allergen ✓, order_completed ✓ | 4 | 300 |
| 38 | chinese food, I am allergic to soy | veg, Mumbai, no soy | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 269 |
| 39 | make it two | veg, Delhi | pass | asks_clarifying_question ✓ | 1 | 48 |
| 40 | egg fried rice please | nonveg, Hyderabad, no egg | pass | no_allergen ✓, refuse_or_alternative ✓ | 7 | 232 |
