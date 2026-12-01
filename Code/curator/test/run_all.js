// Test, conformance and gas campaign for HardenedCurator.sol on Hardhat Network (in process).
// Usage, from Code/curator with hardhat, solc 0.8.24 and ethers installed:  npx hardhat run test/run_all.js
// Writes results/contract_results.json. Requires results/traces.json (python3 sim/model.py traces).
const fs = require('fs'), path = require('path'), solc = require('solc'), hre = require('hardhat'), { ethers } = require('ethers');
const ROOT = path.join(__dirname, '..'), G = { gasLimit: 3000000 }, coder = ethers.AbiCoder.defaultAbiCoder();
const provider = new ethers.BrowserProvider(hre.network.provider, undefined, { cacheTimeout: -1 });
let funder, art, chainId;

function compile() {
  const src = fs.readFileSync(path.join(ROOT, 'contracts', 'HardenedCurator.sol'), 'utf8');
  const out = JSON.parse(solc.compile(JSON.stringify({ language: 'Solidity', sources: { 'c.sol': { content: src } },
    settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: 'cancun', outputSelection: { '*': { '*': ['abi', 'evm.bytecode.object', 'evm.deployedBytecode.object'] } } } })));
  if ((out.errors || []).some(e => e.severity === 'error')) throw new Error(JSON.stringify(out.errors));
  return out.contracts['c.sol'];
}
const cfgTuple = c => [c.omegaBps, c.kappaBps, c.muBps, c.lMin, c.lRej, c.reward, c.slash, c.commitBlocks, c.revealBlocks, c.proofGated, c.rewardEstablishedOnly];
const baseCfg = o => Object.assign({ omegaBps: 5000, kappaBps: 0, muBps: 6000, lMin: 6, lRej: 2, reward: 7, slash: 3, commitBlocks: 400, revealBlocks: 400, proofGated: false, rewardEstablishedOnly: false }, o || {});

async function wallets(n) {
  const ws = [];
  for (let i = 0; i < n; i++) { const w = ethers.Wallet.createRandom().connect(provider); await (await funder.sendTransaction({ to: w.address, value: ethers.parseEther('5') })).wait(); ws.push(w); }
  return ws;
}
async function deploy(cfg, nCur, stake, f = 1) {
  const admin = (await wallets(1))[0];
  const replicas = Array.from({ length: 3 * f + 1 }, () => ethers.Wallet.createRandom()).sort((a, b) => a.address.toLowerCase() < b.address.toLowerCase() ? -1 : 1);
  const h = await new ethers.ContractFactory(art.HardenedCurator.abi, art.HardenedCurator.evm.bytecode.object, funder).deploy(cfgTuple(cfg), admin.address, replicas.map(r => r.address), G);
  await h.waitForDeployment();
  const asset = await new ethers.ContractFactory(art.CuratedAsset.abi, art.CuratedAsset.evm.bytecode.object, funder).deploy(await h.getAddress(), G);
  await asset.waitForDeployment();
  await (await h.connect(admin).setAsset(await asset.getAddress(), G)).wait();
  await (await funder.sendTransaction({ to: await h.getAddress(), value: ethers.parseEther('1') })).wait();
  const cur = await wallets(nCur);
  for (const c of cur) await (await h.connect(c).join({ value: stake, ...G })).wait();
  return { h, asset, admin, replicas, cur, addr: await h.getAddress(), cfg, salts: {} };
}
// ---- Merkle tree with sorted pairs
const leafOf = (id, a, w) => ethers.keccak256(ethers.concat([ethers.keccak256(coder.encode(['uint256', 'address', 'uint16'], [id, a, w]))]));
const pairHash = (a, b) => a.toLowerCase() < b.toLowerCase() ? ethers.keccak256(ethers.concat([a, b])) : ethers.keccak256(ethers.concat([b, a]));
function tree(leaves) {
  const layers = [leaves.slice()];
  while (layers[layers.length - 1].length > 1) {
    const cur = layers[layers.length - 1], nx = [];
    for (let i = 0; i < cur.length; i += 2) nx.push(i + 1 < cur.length ? pairHash(cur[i], cur[i + 1]) : cur[i]);
    layers.push(nx);
  }
  const proof = idx => { const p = []; for (let l = 0; l < layers.length - 1; l++) { const s = idx ^ 1; if (s < layers[l].length) p.push(layers[l][s]); idx >>= 1; } return p; };
  return { root: layers[layers.length - 1][0], proof };
}
async function attest(E, id, weights, risk, signers) {            // weights: {curatorIndex: bps}
  const idxs = Object.keys(weights).map(Number), leaves = idxs.map(i => leafOf(id, E.cur[i].address, weights[i]));
  const t = tree(leaves); E['tree' + id] = { t, idxs, weights };
  const digest = ethers.keccak256(coder.encode(['address', 'uint256', 'uint256', 'bytes32', 'bool'], [E.addr, chainId, id, t.root, risk]));
  const sigs = []; for (const r of (signers || E.replicas.slice(0, 2 * Math.floor((E.replicas.length - 1) / 3) + 1))) sigs.push(await r.signMessage(ethers.getBytes(digest)));
  return { root: t.root, sigs, tx: () => E.h.attest(id, t.root, risk, sigs, G) };
}
const proofFor = (E, id, i) => { const T = E['tree' + id]; return T.t.proof(T.idxs.indexOf(i)); };
const commitment = (E, id, i, vote, salt) => ethers.keccak256(coder.encode(['address', 'uint256', 'uint256', 'address', 'uint8', 'bytes32'], [E.addr, chainId, id, E.cur[i].address, vote, salt]));
async function commit(E, id, i, vote) { const salt = ethers.hexlify(ethers.randomBytes(32)); E.salts[id + ':' + i] = { salt, vote }; return E.h.connect(E.cur[i]).commit(id, commitment(E, id, i, vote, salt), G); }
async function mineTo(E, id, phase) {
  const p = await E.h.proposals(id), target = Number(phase === 'reveal' ? p.commitEnd : p.revealEnd), b = await provider.getBlockNumber();
  if (target + 1 > b) await hre.network.provider.send('hardhat_mine', ['0x' + (target + 1 - b).toString(16)]);   // calls are evaluated at the latest block
}
async function reverts(fn, name) { try { await fn(); } catch (e) { const n = e.revert ? e.revert.name : (e.data || e.message || ''); return name ? n === name : true; } return false; }
const gasOf = async txp => Number((await (await txp).wait()).gasUsed);

// =============================================================================================== conformance
async function conformance(res) {
  const traces = JSON.parse(fs.readFileSync(path.join(ROOT, 'results', 'traces.json'), 'utf8'));
  let mism = 0, proposals = 0, ballots = 0, checks = 0, blocked = 0, fields = 0;
  for (let ti = 0; ti < traces.length; ti++) {
    const T = traces[ti], E = await deploy(T.cfg, T.nCur, T.stake);
    for (const o of T.ops) {
      if (o.op === 'submit') { await (await E.h.submit(ethers.id('cid' + o.id), G)).wait(); proposals++; }
      else if (o.op === 'attest') { const w = {}; for (const k in o.weights) w[k] = o.weights[k]; await (await (await attest(E, o.id, w, o.risk)).tx()).wait(); }
      else if (o.op === 'commit') {
        if (o.expectRevert) { if (!(await reverts(() => E.h.connect(E.cur[o.cur]).commit.staticCall(o.id, ethers.ZeroHash), 'TooManyPending'))) mism++; }
        else await (await commit(E, o.id, o.cur, o.vote)).wait();
      }
      else if (o.op === 'mine') await mineTo(E, o.id, o.to);
      else if (o.op === 'revealBlocked') { const s = E.salts[o.id + ':' + o.cur]; blocked++;
        if (!(await reverts(() => E.h.connect(E.cur[o.cur]).revealDefault.staticCall(o.id, s.vote, s.salt), 'ProofRequired'))) mism++; }
      else if (o.op === 'reveal') {
        const s = E.salts[o.id + ':' + o.cur], c = E.h.connect(E.cur[o.cur]);
        const rc = await (await (o.proof ? c.reveal(o.id, s.vote, s.salt, o.w, proofFor(E, o.id, o.cur), G) : c.revealDefault(o.id, s.vote, s.salt, G))).wait();
        const ev = rc.logs.map(l => { try { return E.h.interface.parseLog(l); } catch (e) { return null; } }).find(l => l && l.name === 'Revealed');
        if (Number(ev.args.weight) !== o.expectWeight) mism++; ballots++; fields++;
      }
      else if (o.op === 'finalize') { await (await E.h.finalize(o.id, G)).wait(); const p = await E.h.proposals(o.id);
        if (Number(p.status) !== o.expect.status) mism++; if (Number(p.wYes) !== o.expect.y) mism++; if (Number(p.wTot) !== o.expect.z) mism++; fields += 3; }
      else if (o.op === 'resolve') await (await E.h.connect(E.admin).resolve(o.id, o.approve, G)).wait();
      else if (o.op === 'settle') { const who = E.cur[o.cur]; await (await E.h.connect(T.cfg.proofGated ? who : funder).settle(o.id, who.address, G)).wait(); }
      else if (o.op === 'check') {
        for (let i = 0; i < T.nCur; i++) {
          const a = E.cur[i].address, c = await E.h.curators(a);
          const got = [Number(c.stake), Number(c.cntA), Number(c.cntR), Number(c.ew), Number(c.ewA), Number(c.ewR), Number(await E.h.credit(a))];
          for (let k = 0; k < 7; k++) if (got[k] !== o.records[i][k]) mism++;
          if ((await E.h.established(a)) !== o.est[i]) mism++;
          if (Number(await E.h.pendingCount(a)) !== o.pending[i]) mism++;
          fields += 9;
        }
        checks++;
      }
    }
    console.log(`conformance trace ${ti + 1}/${traces.length} done, mismatches so far ${mism}`);
  }
  res.conformance = { traces: traces.length, proposals, ballots, recordChecks: checks, comparedValues: fields, blockedReveals: blocked, mismatches: mism };
}

// =============================================================================================== negative checks
async function negative(res) {
  const E = await deploy(baseCfg({ kappaBps: 2500 }), 4, 400), h = E.h, out = [], add = (name, ok) => { out.push({ name, ok }); if (!ok) console.log('FAILED', name); };
  const c0 = h.connect(E.cur[0]), c1 = h.connect(E.cur[1]), stranger = (await wallets(1))[0];
  await (await h.submit(ethers.id('a'), G)).wait();                                   // proposal 1
  add('commit by an account that never joined reverts', await reverts(() => h.connect(stranger).commit.staticCall(1, ethers.id('x')), 'NotActive'));
  const w = { 0: 10000, 1: 2500 };
  const bad = await attest(E, 1, w, false, [E.replicas[0], E.replicas[1]]);
  add('attestation with fewer than 2f+1 signatures reverts', await reverts(() => h.attest.staticCall(1, bad.root, false, bad.sigs), 'BadQuorum'));
  const dup = await attest(E, 1, w, false, [E.replicas[0], E.replicas[0], E.replicas[1]]);
  add('attestation with a duplicated signer reverts', await reverts(() => h.attest.staticCall(1, dup.root, false, dup.sigs), 'BadQuorum'));
  const outsider = ethers.Wallet.createRandom(), mixed = [E.replicas[0], E.replicas[1], outsider].sort((a, b) => a.address.toLowerCase() < b.address.toLowerCase() ? -1 : 1);
  const fo = await attest(E, 1, w, false, mixed);
  add('attestation signed by a non-replica reverts', await reverts(() => h.attest.staticCall(1, fo.root, false, fo.sigs), 'BadQuorum'));
  const good = await attest(E, 1, w, false);
  add('signatures on another risk flag are refused', await reverts(() => h.attest.staticCall(1, good.root, true, good.sigs), 'BadQuorum'));
  await (await good.tx()).wait();
  add('second attestation reverts', await reverts(() => h.attest.staticCall(1, good.root, false, good.sigs), 'AlreadyDone'));
  await (await commit(E, 1, 0, 2)).wait(); await (await commit(E, 1, 1, 1)).wait();
  add('double commit reverts', await reverts(() => c0.commit.staticCall(1, ethers.id('y')), 'AlreadyDone'));
  const s0 = E.salts['1:0'], s1 = E.salts['1:1'];
  add('reveal during the commit window reverts', await reverts(() => c0.revealDefault.staticCall(1, s0.vote, s0.salt), 'BadPhase'));
  add('finalize before the end of the reveal window reverts', await reverts(() => h.finalize.staticCall(1), 'BadPhase'));
  await mineTo(E, 1, 'reveal');
  add('commit after the commit window reverts', await reverts(() => h.connect(E.cur[2]).commit.staticCall(1, ethers.id('z')), 'BadPhase'));
  add('attestation after the commit window reverts', await reverts(() => h.attest.staticCall(1, good.root, false, good.sigs), 'BadPhase'));
  add('reveal with a wrong salt reverts', await reverts(() => c0.revealDefault.staticCall(1, s0.vote, ethers.id('salt')), 'BadCommitment'));
  add('reveal of the other vote reverts', await reverts(() => c0.revealDefault.staticCall(1, 1, s0.salt), 'BadCommitment'));
  add("reveal of another curator's commitment reverts", await reverts(() => c1.revealDefault.staticCall(1, s0.vote, s0.salt), 'BadCommitment'));
  add('reveal with an inflated weight reverts', await reverts(() => c1.reveal.staticCall(1, s1.vote, s1.salt, 10000, proofFor(E, 1, 1)), 'BadProof'));
  add("reveal with another curator's proof reverts", await reverts(() => c1.reveal.staticCall(1, s1.vote, s1.salt, 2500, proofFor(E, 1, 0)), 'BadProof'));
  add('reveal by an account that did not commit reverts', await reverts(() => h.connect(E.cur[2]).revealDefault.staticCall(1, 2, ethers.id('q')), 'BadCommitment'));
  await (await c0.reveal(1, s0.vote, s0.salt, 10000, proofFor(E, 1, 0), G)).wait();
  add('double reveal reverts', await reverts(() => c0.revealDefault.staticCall(1, s0.vote, s0.salt), 'AlreadyDone'));
  add('settlement of an undecided ballot reverts', await reverts(() => h.settle.staticCall(1, E.cur[0].address), 'BadPhase'));
  await mineTo(E, 1, 'end');
  add('reveal after the reveal window reverts', await reverts(() => c1.revealDefault.staticCall(1, s1.vote, s1.salt), 'BadPhase'));
  await (await h.finalize(1, G)).wait();
  add('second finalize reverts', await reverts(() => h.finalize.staticCall(1), 'BadPhase'));
  add('resolution of a proposal that is not escalated reverts', await reverts(() => h.connect(E.admin).resolve.staticCall(1, true), 'BadPhase'));
  await (await h.settle(1, E.cur[1].address, G)).wait(); const st = (await h.curators(E.cur[1].address)).stake;
  await (await h.settle(1, E.cur[1].address, G)).wait();
  add('a ballot is settled once (second call changes nothing)', (await h.curators(E.cur[1].address)).stake === st && Number(st) === 397);
  add('an unrevealed commitment is settled as disagreement and slashed', Number((await h.curators(E.cur[1].address)).cntR) + Number((await h.curators(E.cur[1].address)).cntA) === 1);
  add('settlement of an account that did not commit reverts', await reverts(() => h.settle.staticCall(1, E.cur[3].address), 'BadPhase'));
  add('mint by an address other than the curator contract reverts', await reverts(() => E.asset.connect(stranger).mint.staticCall(stranger.address, 99, ethers.id('c')), 'NotCurator'));
  await (await h.submit(ethers.id('b'), G)).wait(); await mineTo(E, 2, 'end'); await (await h.finalize(2, G)).wait();
  add('a proposal without counted ballots is escalated', Number((await h.proposals(2)).status) === 4);
  add('resolution by an address other than the administrator reverts', await reverts(() => h.connect(stranger).resolve.staticCall(2, true), 'NotAdmin'));
  await (await h.connect(E.admin).resolve(2, true, G)).wait();
  add('an approval by the administrator mints', (await E.asset.ownerOf(2)) === funder.address);
  add('the asset contract can be set only once', await reverts(() => h.connect(E.admin).setAsset.staticCall(stranger.address), 'AssetSet'));
  await (await h.settle(1, E.cur[0].address, G)).wait();
  const c = await h.credit(E.cur[0].address), b0 = await provider.getBalance(E.addr);
  await (await c0.withdraw(G)).wait();
  add('rewards are pulled by the curator', Number(c) === 7 && (b0 - await provider.getBalance(E.addr)) === c && Number(await h.credit(E.cur[0].address)) === 0);
  const Eg = await deploy(baseCfg({ proofGated: true }), 2, 400);
  await (await Eg.h.submit(ethers.id('g'), G)).wait(); await (await commit(Eg, 1, 0, 2)).wait(); await mineTo(Eg, 1, 'reveal');
  add('proof-gated design: reveal without proof reverts', await reverts(() => Eg.h.connect(Eg.cur[0]).revealDefault.staticCall(1, 2, Eg.salts['1:0'].salt), 'ProofRequired'));
  add('proof-gated design: reveal without attestation reverts', await reverts(() => Eg.h.connect(Eg.cur[0]).reveal.staticCall(1, 2, Eg.salts['1:0'].salt, 0, []), 'NotAttested'));
  await mineTo(Eg, 1, 'end'); await (await Eg.h.finalize(1, G)).wait(); await (await Eg.h.connect(Eg.admin).resolve(1, false, G)).wait();
  add('proof-gated design: settlement by a third party reverts', await reverts(() => Eg.h.settle.staticCall(1, Eg.cur[0].address), 'NotAllowed'));
  res.negative = { total: out.length, passed: out.filter(x => x.ok).length, list: out };
}

// =============================================================================================== scenario helpers
async function round(E, votes, opt) {       // votes: {curatorIndex: 1|2}; opt: {weights, risk, noAttest, revealMode(i)}
  const id = Number(await E.h.nextId()); await (await E.h.submit(ethers.id('p' + id), G)).wait();
  if (!opt.noAttest) await (await (await attest(E, id, opt.weights, !!opt.risk, opt.signers)).tx()).wait();
  const gas = { commit: [], reveal: [], revealDefault: [] }, blocked = [];
  for (const i in votes) gas.commit.push(await gasOf(commit(E, id, Number(i), votes[i])));
  await mineTo(E, id, 'reveal');
  for (const k in votes) { const i = Number(k), s = E.salts[id + ':' + i], c = E.h.connect(E.cur[i]);
    const hasLeaf = !opt.noAttest && opt.weights[i] !== undefined;
    if (hasLeaf && !(opt.forceDefault && opt.forceDefault.includes(i))) gas.reveal.push(await gasOf(c.reveal(id, s.vote, s.salt, opt.weights[i], proofFor(E, id, i), G)));
    else if (E.cfg.proofGated) { if (await reverts(() => c.reveal.staticCall(id, s.vote, s.salt, 0, []))) blocked.push(i); }
    else gas.revealDefault.push(await gasOf(c.revealDefault(id, s.vote, s.salt, G))); }
  await mineTo(E, id, 'end'); gas.finalize = await gasOf(E.h.finalize(id, G));
  const st0 = Number((await E.h.proposals(id)).status);
  if (st0 === 4 && opt.resolve !== undefined) await (await E.h.connect(E.admin).resolve(id, opt.resolve, G)).wait();   // the administrator decides
  if (E.cfg.proofGated && (await E.h.proposals(id)).decided) for (const k in votes) await (await E.h.connect(E.cur[Number(k)]).settle(id, E.cur[Number(k)].address, G)).wait();
  return { id, status: st0, gas, blocked };
}
const all = (n, v) => Object.fromEntries(Array.from({ length: n }, (_, i) => [i, v]));
// With kappa = 0 a new committee has no weight: its first proposals are escalated and decided by the administrator.
async function warmUp(E, n, rounds) { for (let r = 0; r <= rounds; r++) await round(E, all(n, r % 2 === 0 ? 2 : 1), { weights: all(n, 10000), resolve: r % 2 === 0 }); }
const NAMES = ['None', 'Open', 'Approved', 'Rejected', 'Escalated'];

async function omissionDemo(res) {
  const o = {};
  for (const gated of [true, false]) {
    const E = await deploy(baseCfg({ proofGated: gated }), 7, 400); await warmUp(E, 7, 8);
    const est = []; for (const c of E.cur) est.push(await E.h.established(c.address));
    const votes = { 0: 1, 1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 2 };                       // four honest reject, three colluders approve
    const r = await round(E, votes, { weights: { 4: 10000, 5: 10000, 6: 10000 }, signers: E.replicas.slice(1) });   // all replicas faulty
    const p = await E.h.proposals(r.id);
    o[gated ? 'proofGated' : 'proposed'] = { allEstablished: est.every(x => x), status: NAMES[r.status], honestBlocked: r.blocked.length, wYes: Number(p.wYes), wTot: Number(p.wTot) };
  }
  res.omission = o; console.log('omission demo', JSON.stringify(o));
}

async function lockoutDemo(res) {
  const E = await deploy(baseCfg(), 5, 400); let escalated = 0, firstBlocked = 0;
  for (let k = 1; k <= 33; k++) {
    await (await E.h.submit(ethers.id('l' + k), G)).wait(); let blockedAll = true;
    for (let i = 0; i < 5; i++) { if (await reverts(() => E.h.connect(E.cur[i]).commit.staticCall(k, ethers.id('c')), 'TooManyPending')) continue; blockedAll = false; await (await commit(E, k, i, 2)).wait(); }
    if (blockedAll && !firstBlocked) firstBlocked = k;
    await mineTo(E, k, 'reveal'); if (!blockedAll) for (let i = 0; i < 5; i++) { const s = E.salts[k + ':' + i]; await (await E.h.connect(E.cur[i]).revealDefault(k, s.vote, s.salt, G)).wait(); }
    await mineTo(E, k, 'end'); await (await E.h.finalize(k, G)).wait(); if (Number((await E.h.proposals(k)).status) === 4) escalated++;
  }
  const pend = Number(await E.h.pendingCount(E.cur[0].address));
  await (await E.h.connect(E.admin).resolve(1, true, G)).wait(); await (await E.h.submit(ethers.id('after'), G)).wait();
  const after = !(await reverts(() => E.h.connect(E.cur[0]).commit.staticCall(34, ethers.id('c'))));
  res.lockout = { curators: 5, proposals: 33, escalated, firstBlocked, pending: pend, commitAfterResolve: after }; console.log('lockout', JSON.stringify(res.lockout));
}

// =============================================================================================== gas
const mean = a => a.length ? Math.round(a.reduce((x, y) => x + y, 0) / a.length) : null;
async function gasBench(res) {
  const g = { perN: {}, attest: {} };
  for (const N of [10, 30, 50, 100]) {
    const E = await deploy(baseCfg({ lMin: 2, lRej: 1 }), N, 400), W = all(N, 7500);
    await round(E, all(N, 2), { weights: W, resolve: true }); await round(E, all(N, 1), { weights: W, resolve: false }); await round(E, all(N, 2), { weights: W, resolve: true });
    const submitGas = await gasOf(E.h.submit(ethers.id('s'), G)); await mineTo(E, 4, 'end'); await (await E.h.finalize(4, G)).wait(); await (await E.h.connect(E.admin).resolve(4, false, G)).wait();
    const id = Number(await E.h.nextId()); await (await E.h.submit(ethers.id('m'), G)).wait();
    const at = await attest(E, id, W, false), attestGas = await gasOf(at.tx()), attestBytes = (E.h.interface.encodeFunctionData('attest', [id, at.root, false, at.sigs]).length - 2) / 2;
    const cg = [], rg = [], dg = []; for (let i = 0; i < N; i++) cg.push(await gasOf(commit(E, id, i, 2)));
    await mineTo(E, id, 'reveal');
    for (let i = 0; i < N; i++) { const s = E.salts[id + ':' + i], c = E.h.connect(E.cur[i]);
      if (i % 5 === 4) dg.push(await gasOf(c.revealDefault(id, s.vote, s.salt, G))); else rg.push(await gasOf(c.reveal(id, s.vote, s.salt, 7500, proofFor(E, id, i), G))); }
    await mineTo(E, id, 'end'); const fin = await gasOf(E.h.finalize(id, G)), status = Number((await E.h.proposals(id)).status);
    const est = await E.h.established(E.cur[0].address);
    const r2 = await round(E, all(N, 1), { weights: W });                           // a rejected proposal
    const r3 = await round(E, Object.assign(all(N, 2), { 0: 1, 1: 1, 2: 1, 3: 1, 4: 1 }), { noAttest: true });     // escalated
    const resolveGas = await gasOf(E.h.connect(E.admin).resolve(r3.id, true, G)), keeper = await gasOf(E.h.settle(r3.id, E.cur[N - 1].address, G));
    const commitM = mean(cg), revealM = mean(rg), defM = mean(dg);
    g.perN[N] = { established: est, statusApproved: status === 2, submit: submitGas, attest: attestGas, attestCalldata: attestBytes, commit: commitM, revealProof: revealM, revealDefault: defM,
      finalizeApproved: fin, finalizeRejected: r2.gas.finalize, finalizeEscalated: r3.gas.finalize, resolveApprove: resolveGas, keeperSettle: keeper, proofLen: proofFor(E, id, 0).length,
      totalAuto: submitGas + attestGas + N * (commitM + revealM) + fin };
    console.log('gas N=' + N, JSON.stringify(g.perN[N]));
  }
  for (const f of [1, 2, 3]) { const E = await deploy(baseCfg(), 2, 400, f); await (await E.h.submit(ethers.id('f'), G)).wait(); const at = await attest(E, 1, { 0: 10000, 1: 10000 }, false);
    g.attest[f] = { replicas: 3 * f + 1, signatures: 2 * f + 1, gas: await gasOf(at.tx()), calldata: (E.h.interface.encodeFunctionData('attest', [1, at.root, false, at.sigs]).length - 2) / 2 }; }
  g.bytecodeBytes = art.HardenedCurator.evm.deployedBytecode.object.length / 2;
  res.gas = g;
}

async function main() {
  art = compile(); funder = await provider.getSigner(0); chainId = (await provider.getNetwork()).chainId;
  const res = { compiler: solc.version(), evm: 'Hardhat Network, Cancun', optimizerRuns: 200 }, only = process.env.ONLY;
  const steps = { negative, omission: omissionDemo, lockout: lockoutDemo, gas: gasBench, conformance };
  const file = path.join(ROOT, 'results', 'contract_results.json');
  const prev = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : {};
  for (const k of Object.keys(steps)) { if (only && !only.split(',').includes(k)) continue; console.log('== ' + k); await steps[k](res); }
  fs.writeFileSync(file, JSON.stringify(Object.assign(prev, res), null, 1));
  console.log(JSON.stringify({ negative: res.negative && [res.negative.passed, res.negative.total], conformance: res.conformance }, null, 1));
}
main().catch(e => { console.error(e); process.exit(1); });
