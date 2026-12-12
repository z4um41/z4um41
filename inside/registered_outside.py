"""Facts from the child's recorded outside registration, not a persona."""
CODE = 'The outside is an independent registered workload; its application is not installed by the birth provisioner.'


def facts(cfg):
    return cfg['outside_facts']
