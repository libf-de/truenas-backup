#!/usr/bin/env python3

import argparse
import json
import subprocess
import sys
import os
from datetime import datetime
from pathlib import Path

# ANSI color codes
class Colors:
    BOLD = '\033[1m'
    END = '\033[0m'
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    UNDERLINE = '\033[4m'
    END = '\033[0m'

class ZFSBackupManager:
    def __init__(self, pool, structure_file, system_backup_file):
        self.pool = pool
        self.structure_file = structure_file
        self.system_backup_file = system_backup_file
    
    def run_command(self, cmd, capture_output=True, check=True):
        """Run a shell command and return the result."""
        try:
            result = subprocess.run(
                cmd,
                shell=True,
                capture_output=capture_output,
                text=True,
                check=check
            )
            return result
        except subprocess.CalledProcessError as e:
            print(f"Error running command: {cmd}", file=sys.stderr)
            print(f"Error: {e.stderr}", file=sys.stderr)
            raise
    
    def get_datasets(self):
        """Get all datasets under the pool."""
        cmd = f"zfs list -H -r -o name,mountpoint,type {self.pool}"
        result = self.run_command(cmd)
        
        datasets = []
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) >= 3:
                name, mountpoint, dtype = parts[0], parts[1], parts[2]
                if dtype in ['filesystem', 'volume']:
                    datasets.append({'name': name, 'type': dtype})
        
        return datasets
    
    def get_dataset_properties(self, dataset_name):
        """Get all locally set properties for a dataset."""
        cmd = f"zfs get -H -o property,value,source all {dataset_name}"
        result = self.run_command(cmd)
        
        properties = {}
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) >= 3:
                prop, value, source = parts[0], parts[1], parts[2]
                # Only save locally set properties
                if source == 'local':
                    properties[prop] = value
        
        return properties
    
    def backup_structure(self):
        """Backup ZFS structure to JSON file."""
        print(f"Backing up ZFS structure for datasets under {Colors.BOLD}{Colors.BLUE}{self.pool}{Colors.END}...")
        
        datasets = self.get_datasets()
        backup_data = {
            'backup_date': datetime.now().isoformat(),
            'datasets': []
        }
        
        for dataset in datasets:
            print(f"  Processing {Colors.BOLD}{Colors.BLUE}{dataset['name']}{Colors.END}...")
            properties = self.get_dataset_properties(dataset['name'])
            
            backup_data['datasets'].append({
                'name': dataset['name'],
                'type': dataset['type'],
                'properties': properties
            })
        
        # Write to file with pretty formatting
        with open(self.structure_file, 'w') as f:
            json.dump(backup_data, f, indent=2)
        
        print(f"Backup of structure completed, saved to: {Colors.BOLD}{Colors.GREEN}{self.structure_file}{Colors.END}")
    
    def restore_structure(self):
        """Restore ZFS structure from JSON file."""
        
        if not Path(self.structure_file).exists():
            print(f"{Colors.RED}Error:{Colors.END} Backup file not found: {Colors.BOLD}{self.structure_file}{Colors.END}", file=sys.stderr)
            sys.exit(1)

        print(f"Restoring ZFS structure from {Colors.BOLD}{Colors.CYAN}{self.structure_file}{Colors.END}...")
        
        with open(self.structure_file, 'r') as f:
            backup_data = json.load(f)
        
        readonly_props = {'creation', 'used', 'available', 'referenced', 
                         'compressratio', 'refcompressratio', 'volsize'}
        
        for dataset in backup_data['datasets']:
            name = dataset['name']
            dtype = dataset['type']
            properties = dataset['properties']
            
            print(f"Creating dataset: {Colors.BOLD}{Colors.BLUE}{name}{Colors.END} (type: {dtype})")
            
            # Check if dataset exists
            check_cmd = f"zfs list {name}"
            result = self.run_command(check_cmd, check=False)
            
            if result.returncode != 0:
                # Create the dataset
                if dtype == 'volume':
                    volsize = properties.get('volsize', '1G')
                    create_cmd = f"zfs create -V {volsize} {name}"
                else:
                    create_cmd = f"zfs create {name}"
                
                self.run_command(create_cmd)
            else:
                print(f"{Colors.YELLOW}  Warning:{Colors.END}Dataset already exists, skipping creation")
            
            # Apply properties
            for prop, value in properties.items():
                if prop in readonly_props:
                    continue
                
                set_cmd = f"zfs set {prop}={value} {name}"
                result = self.run_command(set_cmd, check=False)
                
                if result.returncode != 0:
                    print(f"{Colors.YELLOW}    Warning:{Colors.END} Could not set {Colors.BOLD}{prop}{Colors.END}")
        
        print(f"{Colors.GREEN}Restore structure completed!{Colors.END}")
    
    def backup_system_dataset(self):
        """Backup .system dataset with snapshot."""
        system_path = f"{self.pool}/.system"
        timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        
        check_cmd = f"zfs list {system_path}"
        result = self.run_command(check_cmd, check=False)
        
        if result.returncode != 0:
            print(f"{Colors.YELLOW}Warning: System dataset '{Colors.END}{Colors.BOLD}{system_path}{Colors.END}{Colors.YELLOW}' does not exist, skipping system backup")
            return
        
        print(f"\nBacking up system dataset {Colors.BOLD}{Colors.BLUE}{system_path}{Colors.END}")
        
        try:
            self.run_command(f"zfs snapshot {system_path}@backup")
            
            send_cmd = f"zfs send {system_path}@backup | zstd -c > {self.system_backup_file}"
            self.run_command(send_cmd)
            
            destroy_result = self.run_command(f"zfs destroy {system_path}@backup", check=False)
            
            if destroy_result.returncode != 0:
                print(f"{Colors.YELLOW}Warning:{Colors.END} Failed to delete snapshot {Colors.BOLD}{system_path}@backup{Colors.END}")
                print(f"You may need to manually delete it with: zfs destroy {system_path}@backup")
            
            file_size = Path(self.system_backup_file).stat().st_size
            size_mb = file_size / (1024 * 1024)
            print(f"Wrote .system backup to {Colors.BOLD}{Colors.GREEN}{self.system_backup_file}{Colors.END} ({Colors.BOLD}{size_mb:.2f} MB{Colors.END})")
            
        except subprocess.CalledProcessError:
            # Clean up snapshot on error
            self.run_command(f"zfs destroy {system_path}@backup", check=False)
            raise
    
    def restore_system_dataset(self, restore_file):
        """Restore .system dataset from backup."""
        system_path = f"{self.pool}/.system"
        
        if not Path(restore_file).exists():
            print(f"{Colors.RED}Error:{Colors.END} Restore file not found: {Colors.BOLD}{restore_file}{Colors.END}", file=sys.stderr)
            sys.exit(1)
        
        # Check if target dataset exists
        check_cmd = f"zfs list {system_path}"
        result = self.run_command(check_cmd, check=False)
        
        if result.returncode == 0:
            print(f"{Colors.YELLOW}Warning:{Colors.END} Target dataset '{Colors.BOLD}{Colors.BLUE}{system_path}{Colors.END}' already exists")
            confirm = input("Do you want to destroy it and restore from backup? (yes/no): ")
            
            if confirm.lower() != 'yes':
                print(f"{Colors.RED}Restore cancelled{Colors.END}")
                return
            
            print("Destroying existing dataset...")
            self.run_command(f"zfs destroy -r {system_path}")
        
        print(f"\nRestoring system dataset")
        print(f"from {Colors.BOLD}{Colors.CYAN}{restore_file}{Colors.END} to dataset {Colors.BOLD}{Colors.BLUE}{system_path}{Colors.END}")
        
        # Restore with zstd decompression
        restore_cmd = f"zstd -dc {restore_file} | zfs receive {system_path}"
        self.run_command(restore_cmd)
        
        print(f"{Colors.GREEN}System dataset restored successfully:{Colors.END} {Colors.BOLD}{system_path}{Colors.END}")


def main():
    current_date = datetime.now().strftime('%Y-%m-%d_%H-%M')
    default_folder = f"zfs-backup-{current_date}"

    default_struct = Path.joinpath(Path.cwd(), default_folder, "backup-structure.json")
    default_system = Path.joinpath(Path.cwd(), default_folder, "backup-system.zfs.zst")

    if(not Path(default_folder).exists()):
        os.makedirs(default_folder)

    parser = argparse.ArgumentParser(
        description='Backup and restore ZFS pool structure and .system dataset',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
By default, backups are saved in a folder \"zfs-backup-<date>\" in the current directory.

Examples:
  %(prog)s backup -p nas-data -s
  %(prog)s backup -p tank -f tank.json -s custom-system.zfs.zst
  %(prog)s restore -f backup.json -s system-backup.zfs.zst
        """
    )
    
    parser.add_argument('command', choices=['backup', 'restore'],
                       help='Command to execute: backup or restore')
    parser.add_argument('-p', '--pool', default='nas-data',
                       help='Pool name (default: nas-data)')
    parser.add_argument('-f', '--file', default=default_struct,
                       help='Structure backup file (default: backup-structure.json)')
    parser.add_argument('-s', '--system', nargs='?', const=default_system,
                       metavar='FILE',
                       help='Also backup/restore .system dataset (default file: backup-system.zfs.zst)')
    
    args = parser.parse_args()

    if os.geteuid() != 0 and args.system:
        print("Error: This script must be run as root", file=sys.stderr)
        print("Please run with: sudo python3 backup.py ...", file=sys.stderr)
        sys.exit(1)
    
    system_backup_file = args.system if args.command == 'backup' and args.system else 'system-backup.zfs.zst'
    manager = ZFSBackupManager(args.pool, args.file, system_backup_file)
    
    try:
        if args.command == 'backup':
            manager.backup_structure()
            if args.system:
                manager.backup_system_dataset()
        
        elif args.command == 'restore':
            manager.restore_structure()
            if args.system:
                manager.restore_system_dataset(args.system)
    
    except KeyboardInterrupt:
        print("\nOperation cancelled by user", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
