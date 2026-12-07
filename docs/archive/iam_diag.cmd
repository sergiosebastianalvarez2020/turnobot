@"C:\Program Files\Amazon\AWSCLIV2\aws.exe" iam get-instance-profile --instance-profile-name instanceRole --profile turnobot-readonly --region us-east-2
@"C:\Program Files\Amazon\AWSCLIV2\aws.exe" iam list-attached-role-policies --role-name instanceRole --profile turnobot-readonly --region us-east-2
@"C:\Program Files\Amazon\AWSCLIV2\aws.exe" iam list-role-policies --role-name instanceRole --profile turnobot-readonly --region us-east-2
@"C:\Program Files\Amazon\AWSCLIV2\aws.exe" ssm describe-instance-information --filters Key=InstanceIds,Values=i-008fce10e17156007 --profile turnobot-readonly --region us-east-2
@"C:\Program Files\Amazon\AWSCLIV2\aws.exe" ssm send-command --help 2>&1 | findstr /i "ssm:SendCommand" || echo "no help output"
@"C:\Program Files\Amazon\AWSCLIV2\aws.exe" ssm list-commands --filters InstanceId=i-008fce10e17156007 --profile turnobot-readonly --region us-east-2 2>&1 || echo "list-commands failed or no commands"
@"C:\Program Files\Amazon\AWSCLIV2\aws.exe" ssm describe-instance-information --filters Key=InstanceIds,Values=i-008fce10e17156007 --profile turnobot-readonly --region us-east-2