#!/usr/bin/env python3
import boto3
session = boto3.Session(profile_name='turnobot-readonly', region_name='us-east-2')
client = session.client('ec2')

# Describe instance detailed
resp = client.describe_instances(InstanceIds=['i-008fce10e17156007'])
reservation = resp['Reservations'][0]
inst = reservation['Instances'][0]

print('=== Tags ===')
tags = inst.get('Tags', [])
if tags:
    for t in tags:
        if isinstance(t, dict):
            k = t.get('Key', '?')
            v = t.get('Value', '?')
            print(' Tag:', k, '=', v)
        else:
            print(' Tag:', t)
else:
    print(' No tags')

# Root device
rd = inst.get('RootDeviceType')
print('=== Root Device Type ===')
print(rd if rd else 'N/A')

# Hypervisor
hv = inst.get('Hypervisor')
print('=== Hypervisor ===')
print(hv if hv else 'N/A')

# Monitoring
mon = inst.get('Monitoring')
if mon and 'State' in mon:
    print('=== Monitoring State ===')
    print(mon['State'])
else:
    print('=== Monitoring State ===')
    print('N/A')

# Placement
pl = inst.get('Placement')
if pl and 'AvailabilityZone' in pl:
    print('=== Availability Zone ===')
    print(pl['AvailabilityZone'])
else:
    print('=== Availability Zone ===')
    print('N/A')

# Subnet ID
print('=== Subnet ID ===')
print(inst.get('SubnetId', 'N/A') or 'N/A')

# VPC ID
print('=== VPC ID ===')
print(inst.get('VpcId', 'N/A') or 'N/A')

# SourceDestCheck
sdc = inst.get('SourceDestCheck')
print('=== SourceDestCheck ===')
print(sdc if sdc else 'N/A')

# Client token
ct = inst.get('ClientToken')
print('=== Client Token ===')
print(ct if ct else 'N/A')

# State reason
sr = inst.get('StateReason')
if sr:
    print('=== State Reason ===')
    print('Code:', sr.get('Code', '?'), 'Message:', sr.get('Message', '?'))
else:
    print('=== State Reason ===')
    print('No state reason')

print('\\n=== Security Groups ===')
sg_ids = inst.get('SecurityGroups', [])
print('SG IDs:', sg_ids)
for sg in sg_ids:
    sg_name = sg.get('GroupName', 'N/A') if isinstance(sg, dict) else 'N/A'
    print(' SG:', sg_name)

print('\\n=== Instance Type ===')
it = inst.get('InstanceType')
print(it if it else 'N/A')

# Platform
plf = inst.get('Platform')
print('=== Platform ===')
print(plf if plf else 'N/A')

# ENA Support
ena = inst.get('EnaSupport')
print('=== ENA Support ===')
print(ena if ena else 'N/A')

# State
state = inst.get('State', {})
print('=== State ===')
print(state.get('Name', 'N/A') if isinstance(state, dict) else state)

# Instance ID
iid = inst.get('InstanceId')
print('=== Instance ID ===')
print(iid if iid else 'N/A')

# Public IP
pip = inst.get('PublicIpAddress')
print('=== Public IP ===')
print(pip if pip else 'N/A')

# Private IP
pri = inst.get('PrivateIpAddress')
print('=== Private IP ===')
print(pri if pri else 'N/A')

print('\\n=== Summary ===')
print('Instance ID:', iid or 'N/A')
print('State:', state.get('Name', 'N/A') if isinstance(state, dict) else 'N/A')
print('Public IP:', pip or 'N/A')
print('Private IP:', pri or 'N/A')
print('Type:', it or 'N/A')
print('AZ:', pl.get('AvailabilityZone', 'N/A') if pl else 'N/A')
print('Account: 528120377808')
print('User: turnobot-agent-readonly')