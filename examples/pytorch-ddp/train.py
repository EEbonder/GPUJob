"""Run only on permitted idle GPUs via --launcher torchrun."""
import datetime
import json
import os
from pathlib import Path
import torch
import torch.distributed as dist
from torch.nn.parallel import DistributedDataParallel

rank = int(os.environ["LOCAL_RANK"])
world = int(os.environ["GPUJOB_NGPUS"])
assert world == int(os.environ["WORLD_SIZE"]) == torch.cuda.device_count()
torch.cuda.set_device(rank)
device = torch.device("cuda", rank)
dist.init_process_group("nccl", timeout=datetime.timedelta(seconds=30))
try:
    module = torch.nn.Linear(1, 1, bias=False, dtype=torch.float64, device=device)
    with torch.no_grad():
        module.weight.fill_(float(rank))
    model = DistributedDataParallel(module, device_ids=[rank])
    x = torch.tensor([[rank + 1.0]], device=device, dtype=torch.float64)
    opt = torch.optim.SGD(model.parameters(), lr=0.02)
    for step in range(5):
        opt.zero_grad()
        loss = ((model(x) - 2 * x) ** 2).mean()
        loss.backward()
        expected = 2 * (module.weight.item() - 2) * sum(i * i for i in range(1, world + 1)) / world
        assert abs(module.weight.grad.item() - expected) < 1e-10
        opt.step()
    total = x.detach().clone()
    dist.all_reduce(total)
    assert total.item() == world * (world + 1) // 2
    weights = [torch.empty_like(module.weight) for _ in range(world)]
    dist.all_gather(weights, module.weight.detach())
    assert all(torch.equal(w, module.weight) for w in weights)
    out = Path(os.environ["GPUJOB_OUTPUT"])
    torch.save(module.state_dict(), out / f"rank-{rank}.pt")
    info = dict(
        rank=rank,
        world=world,
        physical=os.environ["GPUJOB_CARDS"],
        uuid=str(torch.cuda.get_device_properties(rank).uuid),
        sum=total.item(),
        weight=module.weight.item(),
        port=int(os.environ["MASTER_PORT"]),
    )
    print(json.dumps(info), flush=True)
    (out / f"rank-{rank}.json").write_text(json.dumps(info))
finally:
    dist.destroy_process_group()
