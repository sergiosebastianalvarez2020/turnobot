#!/usr/bin/env python3
"""EC2 Diagnóstico Completo - TurnoBot modo solo lectura."""
import boto3
import json

session = boto3.Session(profile_name='turnobot-readonly', region_name='us-east-2')
ec2 = session.client('ec2')
instance_id = 'i-008fce10e17156007'

print("EC2 DIAGNÓSTICO TURNOBOT")
print("=" * 60)

# 1. Controles de salud EC2 via describe-instance-status
print("\n1. EC2 Instance Status Checks")
try:
    status_resp = ec2.describe_instance_status(
        InstanceIds=[instance_id],
        IncludeAllInstances=True
    )
    statuses = status_resp.get('InstanceStatuses', [])
    if statuses:
        status = statuses[0]
        print(f"Instance ID: {status.get('InstanceId', 'N/A')}")
        print(f"Instance State: {status.get('InstanceState', {}).get('Name', 'N/A')}")
        print(f"System Status: {status.get('SystemStatus', {}).get('Status', 'N/A')}")
        print(f"Instance Status: {status.get('InstanceStatus', {}).get('Status', 'N/A')}")
        print(f"Previous System Reason: {status.get('SystemStatus', {}).get('Reason', 'N/A')}")
        print(f"Previous Instance Reason: {status.get('InstanceStatus', {}).get('Reason', 'N/A')}")
    else:
        print("No status records found")
except Exception as e:
    print(f"Error: {type(e).__name__}: {str(e)[:200]}")

# 2. Console output via get-console-output --latest
print("\n2. Console Output (último)")
try:
    co_resp = ec2.get_console_output(InstanceId=instance_id)
    output = co_resp.get('Output', '')
    import base64
    try:
        decoded = base64.b64decode(output).decode('utf-8', errors='replace')
    except:
        decoded = output
    print(decoded[:3000] if len(decoded) > 3000 else decoded)
except Exception as e:
    print(f"Error (expected UnauthorizedOperation): {type(e).__name__}")

# 3. Effective instance configuration
print("\n3. Effective Instance Configuration")
try:
    resp = ec2.describe_instances(InstanceIds=[instance_id])
    reservations = resp.get('Reservations', [])
    if reservations:
        inst = reservations[0].get('Instances', [])
        if inst:
            inst = inst[0]  # Take the first (and only) instance
            # IamInstanceProfile
            iip = inst.get('IamInstanceProfile')
            print(f"IamInstanceProfile: {json.dumps(iip, default=str) if iip else 'N/A'}")
            
            # KeyName
            kn = inst.get('KeyName')
            print(f"KeyName: {kn if kn else 'N/A'}")
            
            # Network interfaces count and details
            eni_list = inst.get('NetworkInterfaces', [])
            print(f"Network Interfaces count: {len(eni_list)}")
            for idx, eni in enumerate(eni_list or []):
                if isinstance(eni, dict):
                    eni_id = eni.get('NetworkInterfaceId', 'N/A')
                    desc = eni.get('Description', 'N/A')
                    print(f"  ENI {idx+1} {eni_id}: {desc}")
                    ap = eni.get('Association', {})
                    print(f"    Public IP: {ap.get('PublicIp', 'N/A')}")
                    print(f"    Private IP: {eni.get('PrivateIpAddress', 'N/A')}")
                    # Security Groups en la ENI
                    sg_eni = eni.get('Groups', [])
                    print(f"    Security Groups count: {len(sg_eni)}")
                    for sg_idx, sg in enumerate(sg_eni or []):
                        if isinstance(sg, dict):
                            print(f"      SG {sg_idx+1}: {sg.get('GroupId', '?')}: {sg.get('GroupName', '?')}")
            
            # Security Groups principales del instance level
            sgs = inst.get('SecurityGroups', [])
            print(f"Security Groups (instance level) count: {len(sgs)}")
            for sg_idx, sg in enumerate(sgs or []):
                if isinstance(sg, dict):
                    print(f"  SG {sg_idx+1}: {sg.get('GroupId', '?')}: {sg.get('GroupName', '?')}")
            
            # Instance type, state, etc.
            print(f"Instance Type: {inst.get('InstanceType', 'N/A')}")
            print(f"State: {inst.get('State', {}).get('Name', 'N/A')}")
            print(f"Public IP: {inst.get('PublicIpAddress', 'N/A')}")
            print(f"Private IP: {inst.get('PrivateIpAddress', 'N/A')}")
            print(f"Hypervisor: {inst.get('Hypervisor', 'N/A')}")
            print(f"SourceDestCheck: {inst.get('SourceDestCheck', 'N/A')}")
        else:
            print("No instances found in first reservation")
    else:
        print("No reservations found")
except Exception as e:
    print(f"Error: {type(e).__name__}: {str(e)[:200]}")

# 4. Network ACL associated a la subnet
print("\n4. Network ACL Associated a Subnet")
try:
    resp = ec2.describe_instances(InstanceIds=[instance_id])
    reservations = resp.get('Reservations', [])
    if reservations:
        inst = reservations[0].get('Instances', [])
        if inst and isinstance(inst, list) and len(inst) > 0:
            inst = inst[0]
            subnet_id = inst.get('SubnetId')
            if subnet_id:
                subnet_resp = ec2.describe_subnets(Filters=[{'Name': 'subnet-id', 'Values': [subnet_id]}])
                if subnet_resp.get('Subnets'):
                    subnet = subnet_resp['Subnets'][0]
                    nacl_id = subnet.get('NetworkAclId')
                    print(f"Subnet ID: {subnet_id}")
                    print(f"Network ACL ID: {nacl_id if nacl_id else 'None/None-assoc'}")
                    if nacl_id:
                        nacl_resp = ec2.describe_network_acls(Filters=[{'Name': 'network-acl-id', 'Values': [nacl_id]}])
                        if nacl_resp.get('NetworkAcls'):
                            nacl = nacl_resp['NetworkAcls'][0]
                            print(f"Network ACL Name: {nacl.get('Name', 'N/A')}")
                            entries = nacl.get('Entries', [])
                            print(f"NACL Entry count: {len(entries)} if entries else 0")
                            # Reglas entrantes
                            inbound = [e for e in entries if isinstance(e, dict) and e.get('RuleNumber', 0) <= 32768] if entries else []
                            print(f"NACL Inbound rules: {len(inbound)}")
                            for rule in inbound[:3]:
                                if isinstance(rule, dict):
                                    cidr = rule.get('Cidr', '?')
                                    action = rule.get('RuleAction', 'allow')
                                    proto = rule.get('Protocol', '?')
                                    print(f"  Rule {rule.get('RuleNumber')}: {proto} {action} from {cidr}")
                            # Reglas salientes
                            outbound = [e for e in entries if isinstance(e, dict) and e.get('RuleNumber', 0) > 32768] if entries else []
                            print(f"NACL Outbound rules: {len(outbound)}")
                            for rule in outbound[:3]:
                                if isinstance(rule, dict):
                                    cidr = rule.get('Cidr', '?')
                                    action = rule.get('RuleAction', 'allow')
                                    proto = rule.get('Protocol', '?')
                                    print(f"  Rule {rule.get('RuleNumber')}: {proto} {action} from {cidr}")
                        else:
                            print("No subnet found")
                    else:
                        print("No Subnet ID in instance")
                else:
                    print("No subnets found with that ID")
            else:
                print("No subnet ID")
        else:
            print("No instance data")
except Exception as e:
    print(f"Error: {type(e).__name__}: {str(e)[:200]}")

# 5. Tabla de rutas efectiva - tabla principal de VPC
print("\n5. Effective Route Table (main VPC route table)")
try:
    resp = ec2.describe_instances(InstanceIds=[instance_id])
    reservations = resp.get('Reservations', [])
    vpc_id = None
    if reservations:
        inst = reservations[0].get('Instances', [])
        if inst and isinstance(inst, list) and len(inst) > 0:
            inst = inst[0]
            vpc_id = inst.get('VpcId')
    
    if vpc_id:
        rt_resp = ec2.describe_route_tables(Filters=[{'Name': 'vpc-id', 'Values': [vpc_id]}])
        rt_list = rt_resp.get('RouteTables', [])
        # Buscar la tabla principal (generalmente tiene Tag Name con 'main' o es la primera)
        main_rt = None
        for rt in rt_list:
            tags = rt.get('Tags', [])
            tag_str = ' '.join([f"{t.get('Key','')}:{t.get('Value','')}" for t in tags]) if tags else ''
            is_main = 'main' in str(tag_str).lower() or (len(rt_list) == 1)
            if is_main:
                main_rt = rt
                break
        # Fallback: tomar la primera route table si no encontramos una "main"
        if not main_rt and rt_list:
            main_rt = rt_list[0]
        
        if main_rt:
            print(f"Route Table ID: {main_rt.get('RouteTableId', 'N/A')}")
            print(f"VPC ID: {main_rt.get('VpcId', 'N/A')}")
            print(f"Associations count: {len(main_rt.get('Associations', []))}")
            routes = main_rt.get('Routes', [])
            print(f"Routes count: {len(routes)}")
            # Mostrar rutas significativas (por destino, gateway, etc.)
            for idx, r in enumerate(routes[:15]):
                if isinstance(r, dict):
                    dest = r.get('DestinationIpv4Cdrs', r.get('DestinationIpv6Cdrs', r.get('DestinationPrefix', 'N/A')))
                    gw = r.get('GatewayId', r.get('NatGatewayId', r.get('InstanceId', 'N/A')))
                    state = r.get('State', 'N/A')
                    print(f"  Route {idx+1}: dest={dest[:50] if dest else 'N/A'}, gateway={gw}, state={state}")
        else:
            print("No route tables found for this VPC")
    else:
        print("Could not get VPC ID from instance")
except Exception as e:
    print(f"Error: {type(e).__name__}: {str(e)[:200]}")

# 6. Verificar permisos IAM para SSM/EC2 (solo documentar AccessDenied)
print("\n6. IAM Policy Check (SSM/EC2 permissions)")
try:
    # Intentar obtener el IamInstanceProfile ARN primero
    iip_arn = None
    resp2 = ec2.describe_instances(InstanceIds=[instance_id])
    reservations2 = resp2.get('Reservations', [])
    if reservations2:
        inst2 = reservations2[0].get('Instances', [])
        if inst2 and isinstance(inst2, list) and len(inst2) > 0:
            inst2 = inst2[0]
            iip2 = inst2.get('IamInstanceProfile')
            if iip2:
                iip_arn = iip2.get('Arn', '')
    print(f"IamInstanceProfile ARN: {iip_arn if iip_arn else 'N/A'}")
    
    # Intentar listar instance profiles IAM
    iam = session.client('iam')
    try:
        list_resp = iam.list_instance_profiles()
        profiles = list_resp.get('InstanceProfiles', [])
        our_profile = None
        for p in profiles:
            pname = p.get('InstanceProfileName', '')
            parn = p.get('Arn', '')
            if 'turnobot' in (pname or '').lower() or 'turnobot' in (parn or '').lower():
                our_profile = p
                break
        if our_profile:
            pname = our_profile.get('InstanceProfileName', 'N/A')
            parn = our_profile.get('Arn', 'N/A')
            print(f"Found matching IAM profile: {pname}")
            print(f"  ARN: {parn}")
            # Intentar listar políticas attachadas
            try:
                attached_resp = iam.list_attached_role_policy_list(
                    InstanceProfileName=our_profile['InstanceProfileName']
                )
                attached = attached_resp.get('AttachedPolicies', [])
                print(f"Attached policies count: {len(attached)}")
                for p in attached[:3]:
                    if isinstance(p, dict):
                        print(f"  Policy: {p.get('PolicyName', '?')} ({p.get('PolicyArn', '?')})")
            except Exception as ae:
                print(f"Could not list attached policies: {type(ae).__name__}")
        else:
            print("No IAM instance profile found with 'turnobot' in name/arn")
            # Listar algunos profiles generales para contexto
            try:
                all_profiles = iam.list_instance_profiles()['InstanceProfiles']
                print(f"Total instance profiles in account: {len(all_profiles)}")
                # Mostrar los primeros 5
                for p in all_profiles[:5]:
                    pn = p.get('InstanceProfileName', 'N/A')
                    pa = p.get('Arn', 'N/A')
                    print(f"  Profile: {pn} -> {pa}")
            except Exception as le:
                print(f"Could not list all profiles: {type(le).__name__}")
    except Exception as ie:
        print(f"IAM error (AccessDenied expected): {type(ie).__name__}: {str(ie)[:200]}")
    
except Exception as e:
    print(f"Error: {type(e).__name__}: {str(e)[:200]}")

print("\n" + "=" * 60)
print("DIAGNÓSTICO COMPLETADO")
print("=" * 60)