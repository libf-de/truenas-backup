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
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    UNDERLINE = '\033[4m'
    END = '\033[0m'

class ZFSBackupManager:
    def __init__(self, pool, backup_dir, backup_datasets=False):
        self.pool = pool
        self.backup_dir = Path(backup_dir)
        self.backup_datasets = backup_datasets
        self.structure_file = self.backup_dir / "backup-structure.json"
        
        # Create backup directory if it doesn't exist
        self.backup_dir.mkdir(parents=True, exist_ok=True)
    
    def confirm_action(self, message, default_no=True):
        """Ask user to confirm a potentially destructive action."""
        prompt = f"{Colors.YELLOW}⚠ WARNING:{Colors.END} {message}\n"
        if default_no:
            prompt += "Type 'yes' to continue: "
            response = input(prompt)
            return response.lower() == 'yes'
        else:
            prompt += "Continue? (yes/no): "
            response = input(prompt)
            return response.lower() == 'yes'
    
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
    
    def get_all_datasets(self):
        """Get ALL datasets under the pool (for informational purposes)."""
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
    
    def get_datasets(self):
        """Get datasets to be backed up (volumes and .system dataset only)."""
        cmd = f"zfs list -H -r -o name,mountpoint,type {self.pool}"
        result = self.run_command(cmd)
        
        datasets = []
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) >= 3:
                name, mountpoint, dtype = parts[0], parts[1], parts[2]
                # Include volumes (zvols) and the .system dataset
                if dtype == 'volume':
                    datasets.append({'name': name, 'type': dtype})
                elif dtype == 'filesystem' and name.endswith('/.system'):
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
    
    def sanitize_filename(self, dataset_name):
        """Convert dataset name to safe filename."""
        # Replace / with _ and remove pool prefix
        safe_name = dataset_name.replace('/', '_')
        return safe_name
    
    def backup_dataset_data(self, dataset_name, dataset_type):
        """Backup a single dataset/zvol using zfs send."""
        snapshot_name = f"{dataset_name}@backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        safe_name = self.sanitize_filename(dataset_name)
        backup_file = self.backup_dir / f"{safe_name}.zfs.zst"
        
        print(f"  Backing up data for {Colors.BOLD}{Colors.RED}{dataset_name}{Colors.END} ({dataset_type})...")
        
        try:
            # Create snapshot
            self.run_command(f"zfs snapshot {snapshot_name}")
            
            # Send snapshot to compressed file
            send_cmd = f"zfs send {snapshot_name} | zstd -c > {backup_file}"
            self.run_command(send_cmd)
            
            # Get file size
            file_size = backup_file.stat().st_size
            size_mb = file_size / (1024 * 1024)
            print(f"    Wrote backup to {Colors.BOLD}{Colors.GREEN}{backup_file.name}{Colors.END} ({Colors.BOLD}{size_mb:.2f} MB{Colors.END})\n")
            
            return str(backup_file.name)
            
        finally:
            # Always try to clean up the snapshot (no confirmation needed)
            self.run_command(f"zfs destroy {snapshot_name}", check=False)
    
    def backup_structure(self):
        """Backup ZFS structure to JSON file."""
        # Check if backup directory already exists and has files
        if self.structure_file.exists():
            if not self.confirm_action(
                f"Backup file '{self.structure_file}' already exists and will be overwritten.",
                default_no=True
            ):
                print(f"{Colors.RED}Backup cancelled{Colors.END}")
                sys.exit(0)
        
        print(f"Backing up ZFS volumes and .system dataset under {Colors.BOLD}{Colors.BLUE}{self.pool}{Colors.END}...")
        
        # Get all datasets for comparison
        all_datasets = self.get_all_datasets()
        datasets_to_backup = self.get_datasets()
        
        if not datasets_to_backup:
            print(f"{Colors.YELLOW}Warning:{Colors.END} No volumes (zvols) or .system dataset found under pool '{self.pool}'")
            print("This script only backs up volumes and the .system dataset, not other filesystems.")
            sys.exit(0)
        
        # Find datasets that will be in JSON but not backed up
        backup_names = {d['name'] for d in datasets_to_backup}
        not_backed_up = [d for d in all_datasets if d['name'] not in backup_names]

        # Show what will NOT be backed up
        if not_backed_up:
            print(f"\n{Colors.BOLD}{Colors.YELLOW}These datasets will be included in the structure, but {Colors.BOLD}NOT{Colors.END} backed-up:{Colors.END}")
            for dataset in not_backed_up:
                print(f"  - {Colors.CYAN}{dataset['name']}{Colors.END} ({dataset['type']})")
            print(f"{Colors.YELLOW}Note: Only volumes and .system dataset are backed up by this script.{Colors.END}")
        
        # Show what will be backed up
        if self.backup_datasets:
            print(f"\n{Colors.BOLD}The following will be backed up with data:{Colors.END}")
            for dataset in datasets_to_backup:
                dataset_label = ".system dataset" if dataset['name'].endswith('/.system') else "volume"
                print(f"  - {Colors.BLUE}{dataset['name']}{Colors.END} ({dataset_label})")
        else:
            print(f"\n{Colors.BOLD}The following will have structure saved to JSON:{Colors.END}")
            for dataset in datasets_to_backup:
                dataset_label = ".system dataset" if dataset['name'].endswith('/.system') else "volume"
                print(f"  - {Colors.BLUE}{dataset['name']}{Colors.END} ({dataset_label})")
    

        # Confirmation
        if self.backup_datasets:
            if not self.confirm_action(
                f"This will create snapshots and backup {len(datasets_to_backup)} dataset(s)/volume(s).",
                default_no=False
            ):
                print(f"{Colors.RED}Backup cancelled{Colors.END}")
                sys.exit(0)
        else:
            if not self.confirm_action(
                f"This will save structure information for {len(datasets_to_backup)} dataset(s)/volume(s) to JSON.",
                default_no=False
            ):
                print(f"{Colors.RED}Backup cancelled{Colors.END}")
                sys.exit(0)
        
        backup_data = {
            'backup_date': datetime.now().isoformat(),
            'pool': self.pool,
            'datasets': []
        }

        for dataset in all_datasets:
            will_backup = self.backup_datasets and dataset in datasets_to_backup
            print(f"\n  Processing {Colors.BOLD}{Colors.RED if will_backup else Colors.BLUE}{dataset['name']}{Colors.END}...")
            properties = self.get_dataset_properties(dataset['name'])
            
            dataset_info = {
                'name': dataset['name'],
                'type': dataset['type'],
                'properties': properties
            }
            
            # Backup dataset data if requested
            if will_backup:
                try:
                    backup_file = self.backup_dataset_data(dataset['name'], dataset['type'])
                    dataset_info['backup_file'] = backup_file
                except Exception as e:
                    print(f"{Colors.YELLOW}    Warning:{Colors.END} Failed to backup data: {e}")
                    dataset_info['backup_file'] = None
            
            backup_data['datasets'].append(dataset_info)
        
        # Write to file with pretty formatting
        with open(self.structure_file, 'w') as f:
            json.dump(backup_data, f, indent=2)
        
        print(f"\n{Colors.GREEN}Backup completed!{Colors.END}")
        print(f"Structure saved to: {Colors.BOLD}{Colors.GREEN}{self.structure_file}{Colors.END}")
        if self.backup_datasets:
            print(f"Dataset backups saved in: {Colors.BOLD}{Colors.GREEN}{self.backup_dir}{Colors.END}")
    
    def restore_dataset_data(self, dataset_name, backup_file):
        """Restore a single dataset/zvol from backup."""
        backup_path = self.backup_dir / backup_file
        
        if not backup_path.exists():
            print(f"{Colors.YELLOW}    Warning:{Colors.END} Backup file not found: {Colors.BOLD}{backup_file}{Colors.END}")
            return False
        
        print(f"  Restoring data for {Colors.BOLD}{Colors.BLUE}{dataset_name}{Colors.END}...")
        
        # Check if target dataset exists
        check_cmd = f"zfs list {dataset_name}"
        result = self.run_command(check_cmd, check=False)
        
        if result.returncode == 0:
            # Dataset exists - need confirmation to destroy
            dataset_label = ".system dataset" if dataset_name.endswith('/.system') else "volume"
            if not self.confirm_action(
                f"{dataset_label.capitalize()} '{dataset_name}' already exists and will be DESTROYED along with all its data and snapshots before restoring.",
                default_no=True
            ):
                print(f"{Colors.YELLOW}    Skipping restore for {dataset_name}{Colors.END}")
                return False
            
            print(f"    Destroying existing {dataset_label}...")
            self.run_command(f"zfs destroy -r {dataset_name}")
        
        # Restore with zstd decompression
        restore_cmd = f"zstd -dc {backup_path} | zfs receive {dataset_name}"
        self.run_command(restore_cmd)
        
        print(f"    {Colors.GREEN}Restored successfully{Colors.END}")
        return True
    
    def restore_structure(self):
        """Restore ZFS structure from JSON file."""
        
        if not self.structure_file.exists():
            print(f"{Colors.RED}Error:{Colors.END} Backup file not found: {Colors.BOLD}{self.structure_file}{Colors.END}", file=sys.stderr)
            sys.exit(1)

        print(f"Restoring ZFS structure from {Colors.BOLD}{Colors.CYAN}{self.structure_file}{Colors.END}...")
        
        try:
            with open(self.structure_file, 'r') as f:
                backup_data = json.load(f)
        except json.JSONDecodeError as e:
            print(f"{Colors.RED}Error:{Colors.END} Invalid JSON in backup file: {e}", file=sys.stderr)
            sys.exit(1)
        
        # Check if backup is for the correct pool
        if backup_data.get('pool') != self.pool:
            if not self.confirm_action(
                f"Backup is for pool '{backup_data.get('pool')}' but you are restoring to pool '{self.pool}'. This may cause issues.",
                default_no=True
            ):
                print(f"{Colors.RED}Restore cancelled{Colors.END}")
                return
        
        # Show what will be restored
        print(f"\n{Colors.BOLD}The following will be restored:{Colors.END}")
        for dataset in backup_data['datasets']:
            status = "with data" if (self.backup_datasets and dataset.get('backup_file')) else "structure only"
            dataset_label = ".system dataset" if dataset['name'].endswith('/.system') else "volume"
            print(f"  - {Colors.BLUE}{dataset['name']}{Colors.END} ({dataset_label}) [{status}]")
        
        # Final confirmation before any restore operations
        if not self.confirm_action(
            f"This will create/modify {len(backup_data['datasets'])} dataset(s)/volume(s) on pool '{self.pool}'.",
            default_no=False
        ):
            print(f"{Colors.RED}Restore cancelled{Colors.END}")
            return
        
        readonly_props = {'creation', 'used', 'available', 'referenced', 
                         'compressratio', 'refcompressratio', 'volsize',
                         'logicalused', 'usedbysnapshots', 'usedbydataset'}
        
        for dataset in backup_data['datasets']:
            name = dataset['name']
            dtype = dataset['type']
            properties = dataset['properties']
            backup_file = dataset.get('backup_file')
            
            dataset_label = ".system dataset" if name.endswith('/.system') else "volume"
            print(f"Processing {dataset_label}: {Colors.BOLD}{Colors.BLUE}{name}{Colors.END} (type: {dtype})")
            
            # If we have a backup file, restore from it (which creates the dataset)
            if backup_file and self.backup_datasets:
                if self.restore_dataset_data(name, backup_file):
                    # Dataset was restored, now apply additional properties
                    for prop, value in properties.items():
                        if prop in readonly_props:
                            continue
                        
                        set_cmd = f"zfs set {prop}={value} {name}"
                        result = self.run_command(set_cmd, check=False)
                        
                        if result.returncode != 0:
                            print(f"{Colors.YELLOW}    Warning:{Colors.END} Could not set {Colors.BOLD}{prop}{Colors.END}")
                    continue
            
            # Otherwise, create the dataset structure only
            check_cmd = f"zfs list {name}"
            result = self.run_command(check_cmd, check=False)
            
            if result.returncode != 0:
                # Create the dataset
                if dtype == 'volume':
                    if 'volsize' not in properties:
                        print(f"{Colors.YELLOW}  Warning:{Colors.END} No volsize found for zvol, using default 1G")
                    volsize = properties.get('volsize', '1G')
                    create_cmd = f"zfs create -V {volsize} {name}"
                else:
                    # It's a filesystem (.system)
                    create_cmd = f"zfs create {name}"
                
                self.run_command(create_cmd)
                print(f"  Created {dataset_label} structure")
            else:
                print(f"{Colors.YELLOW}  Warning:{Colors.END} {dataset_label.capitalize()} already exists, skipping creation")
            
            # Apply properties
            for prop, value in properties.items():
                if prop in readonly_props:
                    continue
                
                set_cmd = f"zfs set {prop}={value} {name}"
                result = self.run_command(set_cmd, check=False)
                
                if result.returncode != 0:
                    print(f"{Colors.YELLOW}    Warning:{Colors.END} Could not set {Colors.BOLD}{prop}{Colors.END}")
        
        print(f"\n{Colors.GREEN}Restore completed!{Colors.END}")


def main():
    current_date = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    default_dir = f"zfs-backup-{current_date}"

    parser = argparse.ArgumentParser(
        description='Backup and restore ZFS volumes (zvols) and .system dataset - does NOT backup other filesystems',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
By default, backups are saved in a folder "zfs-backup-<date>" in the current directory.

NOTE: This script ONLY backs up:
  - ZFS volumes (zvols) - typically used for VM disks, iSCSI targets, etc.
  - The .system dataset - TrueNAS system configuration
  
It does NOT backup regular filesystems/datasets.

Examples:
  # Backup structure only (volumes + .system)
  %(prog)s backup -p nas-data
  
  # Backup structure and all contents
  %(prog)s backup -p nas-data -s
  
  # Backup to specific directory
  %(prog)s backup -p nas-data -s -d /mnt/backups/zfs
  
  # Restore structure only
  %(prog)s restore -d zfs-backup-2026-01-30_10-30-00
  
  # Restore structure and data
  %(prog)s restore -d zfs-backup-2026-01-30_10-30-00 -s
        """
    )
    
    parser.add_argument('command', choices=['backup', 'restore'],
                       help='Command to execute: backup or restore')
    parser.add_argument('-p', '--pool', default='nas-data',
                       help='Pool name (default: nas-data)')
    parser.add_argument('-d', '--dir', default=default_dir,
                       help=f'Backup directory (default: {default_dir})')
    parser.add_argument('-s', '--snapshot', action='store_true',
                       help='Also backup/restore dataset contents using snapshots')
    
    args = parser.parse_args()

    if os.geteuid() != 0:
        print(f"{Colors.RED}Error:{Colors.END} This script must be run as root", file=sys.stderr)
        print("Please run with: sudo python3 backup.py ...", file=sys.stderr)
        sys.exit(1)
    
    manager = ZFSBackupManager(args.pool, args.dir, args.snapshot)
    
    try:
        if args.command == 'backup':
            manager.backup_structure()
        
        elif args.command == 'restore':
            manager.restore_structure()
    
    except KeyboardInterrupt:
        print("\n\nOperation cancelled by user", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"\n{Colors.RED}Error:{Colors.END} {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
