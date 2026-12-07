#!/usr/bin/env python3
import boto3
session = boto3.Session(profile_name='turnobot-readonly', region_name='us-east-2')
client = session.client('ec2')

# Describe security groups
sg_ids = ['sg-085cc36a5934fe642']
for sg_id in sg_ids:
    resp = client.describe_security_groups(GroupIds=[sg_id])
    sg = resp['SecurityGroups'][0]
    print('=== Security Group Details ===')
    print('GroupId:', sg.get('GroupId', 'N/A'))
    print('GroupName:', sg.get('GroupName', 'N/A'))
    print('Description:', sg.get('Description', 'N/A'))
    
    print('\n--- Inbound Rules ---')
    for ipr in sg.get('IpPermissions', []):
        proto = ipr.get('IpProtocol', 'all')
        from_port = ipr.get('FromPort', ' ')
        to_port = ipr.get('ToPort', ' ')
        print(f' Protocol: {proto}, Ports: {from_port}-{to_port}')
        ip_ranges = []
        if 'Ipv4RangeSets' in ipr:
            for rs in ipr['Ipv4RangeSets']:
                ip_ranges.extend(rs.get('Items', []))
        elif 'IpRanges' in ipr:
            for rg in ipr['IpRanges']:
                ip_ranges.append(rg.get('CidrIpv4', ' '))
        for ip in ip_ranges:
            print(f'  CIDR: {ip}')
    
    print('\n--- Outbound Rules ---')
    for epr in sg.get('IpPermissionsEgress', []):
        proto = epr.get('IpProtocol', 'all')
        from_port = epr.get('FromPort', ' ')
        to_port = epr.get('ToPort', ' ')
        print(f' Protocol: {proto}, Ports: {from_port}-{to_port}')
        ip_ranges = []
        if 'Ipv4RangeSets' in epr:
            for rs in epr['Ipv4RangeSets']:
                ip_ranges.extend(rs.get('Items', []))
        elif 'IpRanges' in epr:
            for rg in epr['IpRanges']:
                ip_ranges.append(rg.get('CidrIpv4', ' '))
        for ip in ip_ranges:
            print(f'  CIDR: {ip}')

print('\nDone.')
PYEOF
