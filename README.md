# Bounding untrusted off-chain agents in on-chain curation votes

Code and result files for a curation vote in which the smart contract itself bounds how far attested off-chain scores can move the tally. The repository reproduces every number, table and figure of the accompanying paper.

Paths below are relative to `Code/`. Generated LaTeX number files are written to `Sections/` and the figure to `Figures/`.

| Path | Content |
|---|---|
| `curator/contracts/HardenedCurator.sol` | Curation vote: commit-reveal ballots, quorum-signed Merkle attestation, weights clipped by the contract, reveal without proof, mandatory settlement. Constructor options select the proof-gated design and the reward rule for established accounts. |
| `curator/test/run_all.js` | Negative checks, omission attack, escalation backlog, gas benchmark and the differential test between the contract and the reference model (Hardhat Network, in process). |
| `curator/sim/model.py` | Transaction-level reference model of the contract and generator of the conformance traces. |
| `curator/sim/simulator.py` | Monte-Carlo simulator in the contract's integer arithmetic, its self-check against the reference model, and all experiments. |
| `curator/sim/numbers_tex.py` | Result files to `Sections/Numbers.tex`. |
| `curator/results/` | Result files behind the paper's numbers. |
| `exchange_law.py` | Exchange law, budgeted rules and binomial model: exhaustive checks in rational arithmetic, exact probabilities, `Figures/fig_exchange.pdf`, `Sections/NumbersTheory.tex`. |
| `record_cost/` | Cost of building an established record: settlement harness, integer model, differential test and Monte-Carlo study (`Sections/NumbersRecord.tex`). |

## Reproduce

Python 3.10 or later with numpy, scipy and matplotlib; Node.js 18 or later.

```
# contract: tests, demonstrations, gas, conformance with the reference model
cd Code/curator && npm install
python3 sim/model.py traces
npx hardhat run --no-compile test/run_all.js        # writes results/contract_results.json

# simulator: self-check against the reference model, then all experiments (about ten minutes on two cores)
python3 sim/simulator.py selfcheck
python3 sim/simulator.py run 2                       # writes results/sim_results.json, resumes if interrupted
python3 sim/simulator.py numbers                     # writes Sections/Numbers.tex

# theory and cost of a record (run from the project root)
cd ../.. && python3 Code/exchange_law.py && python3 Code/record_cost/record_model.py study
```

The contract is compiled with solc 0.8.24 (optimiser, 200 runs, Cancun). Seeds are fixed, so the simulation results are reproduced exactly.

## Citation

Hamam, H. *Bounding untrusted off-chain agents in on-chain curation votes: contract, reference model and simulator* (v1.0.0). Zenodo, 2026. https://doi.org/10.5281/zenodo.24704348

See also `CITATION.cff`.

## License

MIT (see `LICENSE`).
