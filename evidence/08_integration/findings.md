# 8 · End-to-end SQLite check

A single in-memory conversation connects all six decisions. Cy has already marked R2 and T8. Dee also marked R2. Eve wrote R99 under R2, citing the independent trace T8. A summary S1 omitted R99. Lin collapsed T1. Cy then marked R99.

| Observation | Verified result |
| --- | --- |
| Home before and after the recommendation | The breadth of T1 remained two. The displayed reply changed from R2 to R99. The T8 recommendation survived. |
| Open the recommended contribution | The original named R2 as its parent and T8 as its evidence. Following the reference returned the original trace. |
| Search for TIMER | R99 was the matching source. Lin's fold remained private and unchanged. |
| Read later replies to S1 | No replies initially. One at revision 6. Two at revision 8. An unrelated thread titled “Final answer” was excluded. |
| Retry the same measurement | Both calls returned revision 6. No duplicate entry was added. |
| Resume work | One consumer acknowledged revision 6 and saw T9 and R101. Another independently received R100, T9 and R101. |
| Withdraw R99 | The refreshed pointer reverted to R2. A saved view still identified R99. |

The test shows why an entry revision, the current order and a reader's position are different facts. A recommendation can change a page without creating a post. A post can enter a change stream without affecting the period covered by an existing summary. Acknowledgment by one reader is irrelevant to a second reader.

The compact fixture uses a single writer, a whole-thread summary, simple literal lookup and a complete change stream. Its specific implementation covers only these cases. The other probes separately exercise discovery queues, nested scopes, broader retrieval, connection interleavings and checkpoint failure. The scripts form an executable design reference.
