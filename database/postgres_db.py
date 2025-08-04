import psycopg2
from configuration.config import Config
from logs.logger_ import get_logger
from psycopg2 import pool


class Database:
    host = Config.DATABASE_HOST
    port = Config.DATABASE_PORT
    user = Config.DATABASE_USER
    password = Config.DATABASE_PASSWORD
    database_name = Config.DATABASE_NAME
    logger = get_logger()

    def __init__(self, schema_name):
        self.check_database_exist()

        self.schema_name = schema_name
        connection_pool = pool.SimpleConnectionPool(
            1, 20,
            dbname=self.database_name,
            user=self.user,
            password=self.password,
            host=self.host,
            port=self.port
        )
        self.connection = connection_pool.getconn()
        self.cursor = self.connection.cursor()

        self.check_schema_exist()
        self.create_data_table_if_not_exists()
        self.create_zpid_table_if_not_exists()
        self.set_all_records_to_false()
        self.logger.info('DB initialized!!!')

    def check_schema_exist(self):
        self.cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {self.schema_name};")
        # Commit the changes
        self.connection.commit()

    def create_data_table_if_not_exists(self):
        """Create the table if it doesn't exist, with the specified columns."""

        create_table_query = f"""
        CREATE TABLE IF NOT EXISTS {self.schema_name}.zillow_data (
            id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            url TEXT,
            price TEXT,
            address TEXT,
            street TEXT,
            city TEXT,
            state TEXT,
            zipcode TEXT,
            statustype TEXT,
            statustext TEXT,
            latitude TEXT,
            longitude TEXT,
            beds TEXT,
            baths TEXT,
            area TEXT,
            yearbuilt TEXT,
            lotsize TEXT,
            contact_name TEXT,
            contact_number TEXT,
            timeonzillow TEXT,
            listed_by TEXT,
            is_active BOOLEAN DEFAULT TRUE,
            first_scraped TEXT,
            last_scraped TEXT
        )
        """

        self.cursor.execute(create_table_query)
        self.connection.commit()

    def create_zpid_table_if_not_exists(self):
        """Create the table if it doesn't exist, with the specified columns."""

        create_table_query = f"""
        CREATE TABLE IF NOT EXISTS {self.schema_name}.zpid_data (
            id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            url TEXT,
            zpid TEXT,
            listed_by TEXT,
            resp_dict TEXT
        )
        """

        self.cursor.execute(create_table_query)
        self.connection.commit()

    def get_zpid_data(self, url):
        """Check if a row with the given ID already exists."""
        try:
            self.cursor.execute(
                f"SELECT * FROM {self.schema_name}.zpid_data WHERE url = %s ", (url,)
            )
            row = self.cursor.fetchone()
            return row if row else None
        except Exception as error:
            self.logger.info(f'Database : id_exist {str(error)}')
            return None

    def insert_record(self, record):
        """
        Attempts to insert a new record into the database. If a record with the same ID
        already exists, logs the occurrence and skips the insertion.

        Args:
            record (dict): The record to insert into the database.
        """
        try:
            processed_record = {
                key: (str(value) if value else '')
                for key, value in record.items()
            }
            # Prepare columns and values dynamically
            columns = ', '.join(f'"{key}"' for key in processed_record.keys())
            placeholders = ', '.join(f'%({key})s' for key in processed_record.keys())

            sql = f"""
                INSERT INTO {self.schema_name}.zillow_data ({columns})
                VALUES ({placeholders})
                ON CONFLICT (id) DO NOTHING;
            """

            self.cursor.execute(sql, record)
            self.connection.commit()

            if self.cursor.rowcount > 0:
                self.logger.info(f"Database: Record  inserted successfully.")
            else:
                self.logger.info(f"Database: Record Skipped.")

        except psycopg2.Error as e:
            self.connection.rollback()
            self.logger.info(f"Database: Error inserting record with ID {record.get('id')}: {e}")

        except Exception as e:
            self.connection.rollback()
            self.logger.info(f"Database: Unexpected error inserting record with ID {record.get('id')}: {e}")

    def update_time_on_zillow(self, url, new_time):
        """
        Updates the 'timeOnZillow' field for the record matching the given URL.

        Args:
            url (str): The URL to identify the record.
            new_time (str): The new value for the 'timeOnZillow' field.
        """
        try:
            # Construct the SQL query
            sql = f"""
                UPDATE {self.schema_name}.zillow_data
                SET timeOnZillow = %(new_time)s
                WHERE url = %(url)s;
            """

            # Execute the query
            self.cursor.execute(sql, {
                'url': url,
                'new_time': new_time
            })

            self.connection.commit()

            # Feedback based on update success
            if self.cursor.rowcount > 0:
                self.logger.info(f"Database: Updated timeOnZillow for URL '{url}'.")
            else:
                self.logger.info(f"Database: No record found with URL '{url}'.")

        except psycopg2.Error as e:
            self.connection.rollback()
            self.logger.info(f"Database: Error updating timeOnZillow for URL '{url}': {e}")
        except Exception as e:
            self.connection.rollback()
            self.logger.info(f"Database: Unexpected error updating timeOnZillow for URL '{url}': {e}")

    def insert_zpid(self, record, _id=None):
        """
        Inserts a new record or updates an existing one based on the provided 'id'.

        Args:
            record (dict): The data to insert or update.
            _id (str, optional): The ID of the record to update. If None, inserts a new record.
        """
        try:
            processed_record = {
                key: (str(value) if value else '')
                for key, value in record.items()
            }
            # Prepare columns and values dynamically
            columns = ', '.join(f'"{key}"' for key in processed_record.keys())
            placeholders = ', '.join(f'%({key})s' for key in processed_record.keys())

            # Record does not exist - perform insert
            sql = f"""
                INSERT INTO {self.schema_name}.zpid_data ({columns})
                VALUES ({placeholders})
                ON CONFLICT (id) DO NOTHING;
            """

            self.cursor.execute(sql, record)
            self.connection.commit()

            self.logger.info(f"Database: Record inserted successfully.")

        except psycopg2.Error as e:
            self.connection.rollback()
            self.logger.info(f"Database: Error during operation for ID {_id}: {e}")

        except Exception as e:
            self.connection.rollback()
            self.logger.info(f"Database: Unexpected error for ID {_id}: {e}")

    def check_database_exist(self):
        try:
            conn = psycopg2.connect(
                dbname='postgres',
                user=self.user,
                password=self.password,
                host=self.host,
                port=self.port
            )

            conn.autocommit = True  # Enable auto-commit mode
            cur = conn.cursor()

            # Step 2: Check if the database exists
            cur.execute(f"SELECT 1 FROM pg_database WHERE datname = '{self.database_name}';")
            exists = cur.fetchone()

            # Step 3: Create the database if it does not exist
            if not exists:
                cur.execute(f"CREATE DATABASE {self.database_name};")
                self.logger.info(f"Database '{self.database_name}' created successfully.")
            else:
                self.logger.info(f"Database '{self.database_name}' already exists.")
        except Exception as e:
            self.logger.info("Error:", e)

        try:
            cur.close()
            conn.close()
        except:
            pass

    def check_record_exists(self, url: str, price: str, time_now: str) -> bool:
        """
        Check if a record exists in the zillow_data table based on the url and price.
        If found, set is_active to TRUE for that record.

        Args:
            url (str): The property URL.
            price (str): The price of the property.
            time_now(str): latest time
        Returns:
            bool: True if the record exists (and was updated), False otherwise.
        """
        try:
            # Build the SQL query to select and update in one statement
            query = f"""
                UPDATE {self.schema_name}.zillow_data
                SET is_active = TRUE ,
                last_scraped = %s
                WHERE url = %s AND price = %s
                RETURNING id;
            """

            # Execute the query
            self.cursor.execute(query, (time_now, url, price))
            result = self.cursor.fetchone()

            # Commit the transaction
            self.connection.commit()

            # Return True if a row was affected
            return result is not None

        except Exception as e:
            # Log error and rollback transaction
            print(f"Error checking and updating record: {str(e)}")
            self.connection.rollback()
            return False

    def set_all_records_to_false(self):
        """
        Sets the 'is_processed' field to FALSE for all records in the zpid_data table.
        """
        try:
            update_query = f"""
                UPDATE {self.schema_name}.zillow_data
                SET is_active = FALSE;
            """
            self.cursor.execute(update_query)
            self.connection.commit()
            self.logger.info(f"Successfully updated all records to is_active = FALSE")
        except Exception as e:
            self.connection.rollback()
            self.logger.error(f"Error updating records: {str(e)}")
