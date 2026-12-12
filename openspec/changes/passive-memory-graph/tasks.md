## 1. Edges

- [ ] 1.1 Edge table with kind, distance and the two chunk ids
- [ ] 1.2 Exact edges written from reply-to, thread, sender, mention and cited source
- [ ] 1.3 Similar edges written at index time, with the reverse edge in the same write
- [ ] 1.4 Rebuild of similar edges on embedding model change

## 2. Scores

- [ ] 2.1 Record of the events in each loaded context
- [ ] 2.2 Novelty and familiarity per chunk, per searcher
- [ ] 2.3 Percentile thresholds from the inside's own score history, as visible settings
- [ ] 2.4 Test that a hidden near match changes no score, order, cluster or count

## 3. Passive recall

- [ ] 3.1 Starting chunks chosen by the two scores
- [ ] 3.2 Bounded walk with hop, edge and decay settings; paths on every result
- [ ] 3.3 Clusters and bridge reporting
- [ ] 3.4 Results in the context's passive memory, marked as recalled history

## 4. Gate

- [ ] 4.1 Gate setting that selects the surprise scorer; rules run first
- [ ] 4.2 Decisions recorded with scores
- [ ] 4.3 Shadow mode beside the configured model

## 5. A being's own memory

- [ ] 5.1 Edges and scores over own-memory chunks, partitioned by being
- [ ] 5.2 Passive recall for an outside from its being's own graph
- [ ] 5.3 Test that no other searcher's results depend on a being's own memory
