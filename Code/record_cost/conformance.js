// Differential test: replays the traces of record_model.py on RecordHarness.sol (Hardhat Network, in process) and
// compares every field after every settlement. Also replays the traces against the other reward rule, which must
// disagree (the test discriminates), and measures the gas of one settlement under each rule.
// Usage (from this directory, with hardhat, solc 0.8.24 and ethers installed):  npx hardhat run conformance.js
const fs = require('fs'), path = require('path'), solc = require('solc'), hre = require('hardhat'), { ethers } = require('ethers');

async function main() {
  const src = fs.readFileSync(path.join(__dirname, 'RecordHarness.sol'), 'utf8');
  const out = JSON.parse(solc.compile(JSON.stringify({ language: 'Solidity', sources: { 'RecordHarness.sol': { content: src } },
    settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: 'cancun', outputSelection: { '*': { '*': ['abi', 'evm.bytecode.object'] } } } })));
  if (out.errors && out.errors.some(e => e.severity === 'error')) throw new Error(JSON.stringify(out.errors, null, 1));
  const art = out.contracts['RecordHarness.sol'].RecordHarness;
  const provider = new ethers.BrowserProvider(hre.network.provider, undefined, { cacheTimeout: -1 });
  const signer = await provider.getSigner(0);
  const factory = new ethers.ContractFactory(art.abi, art.evm.bytecode.object, signer);
  const traces = JSON.parse(fs.readFileSync(path.join(__dirname, 'traces.json'), 'utf8'));
  const fields = ['stake', 'cntA', 'cntR', 'ew', 'ewA', 'ewR', 'credit', 'est', 'ok', 'credited'];
  let settlements = 0, mismatches = 0, mutant = 0;
  const replay = async (t, estOnly, count) => {
    const c = t.cfg, h = await factory.deploy(c.L, c.LR, c.mu, c.reward, c.slash, estOnly); await h.waitForDeployment();
    const who = ethers.Wallet.createRandom().address; await (await h.setStake(who, c.stake)).wait();
    let bad = 0;
    for (const s of t.steps) {
      const rc = await (await h.settle(who, s.vote, s.final, { gasLimit: 300000 })).wait();
      const ev = h.interface.parseLog(rc.logs[0]).args, cu = await h.curators(who);
      const got = { stake: Number(cu.stake), cntA: Number(cu.cntA), cntR: Number(cu.cntR), ew: Number(cu.ew), ewA: Number(cu.ewA), ewR: Number(cu.ewR),
        credit: Number(await h.credit(who)), est: await h.established(who), ok: ev.ok, credited: ev.credited };
      for (const f of fields) if (got[f] !== s[f]) bad++;
      if (count) settlements++;
    }
    return bad;
  };
  for (let i = 0; i < traces.length; i++) {
    mismatches += await replay(traces[i], traces[i].estOnly, true);
    mutant += await replay(traces[i], !traces[i].estOnly, false);
    console.log(`trace ${i + 1}/${traces.length} replayed`);
  }
  // gas of one settlement of a matching ballot, newcomer and established account, under each rule
  const gas = {};
  for (const [name, estOnly] of [['all', false], ['estOnly', true]]) {
    const h = await factory.deploy(100, 10, 6000, 7, 2, estOnly); await h.waitForDeployment();
    const who = ethers.Wallet.createRandom().address; await (await h.setStake(who, 1000000)).wait();
    let gNew = 0n, gEst = 0n, nNew = 0n, nEst = 0n;
    for (let k = 0; k < 140; k++) {
      const final = k % 5 !== 0, est = await h.established(who);
      const rc = await (await h.settle(who, final ? 2 : 1, final, { gasLimit: 300000 })).wait();
      if (k >= 20 && !est) { gNew += rc.gasUsed; nNew++; } else if (est) { gEst += rc.gasUsed; nEst++; }
    }
    gas['newcomer_' + name] = Number(gNew / nNew); gas['established_' + name] = Number(gEst / nEst);
  }
  const res = { traces: traces.length, settlements, fieldsPerSettlement: fields.length, mismatches, mutantMismatches: mutant, gas,
    compiler: solc.version(), evm: 'Hardhat Network (cancun)' };
  fs.writeFileSync(path.join(__dirname, 'conformance_results.json'), JSON.stringify(res, null, 1));
  console.log(JSON.stringify(res, null, 1));
  if (mismatches !== 0) process.exit(1);
}
main().catch(e => { console.error(e); process.exit(1); });
