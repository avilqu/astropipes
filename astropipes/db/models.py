from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

class FitsFile(Base):
    """Model representing a FITS file in the database."""
    __tablename__ = 'fits_files'
    
    # Primary key
    id = Column(Integer, primary_key=True)
    
    # File information
    path = Column(String, unique=True, nullable=False)
    date_obs = Column(DateTime, nullable=False)
    target = Column(String)
    
    # Image parameters
    filter_name = Column(String)  # Astronomical filter (L, R, G, B, Ha, O, S, V, etc.)
    stack_frame_count = Column(Integer)  # Frames combined (session stacks); FITS NCOMBINE / NIMAGES
    exptime = Column(Float)
    gain = Column(Float)
    offset = Column(Float)
    focus_position = Column(Integer)  # From FOCUSPOS header
    ccd_temp = Column(Float)
    binning = Column(String)  # e.g., "1x1", "2x2"
    
    # Image dimensions
    size_x = Column(Integer)  # NAXIS1
    size_y = Column(Integer)  # NAXIS2
    
    # Astrometric information
    image_scale = Column(Float)  # arcsec/pixel
    ra_center = Column(Float)    # Right Ascension of center
    dec_center = Column(Float)   # Declination of center
    wcs_type = Column(String)    # WCS solution type
    
    # Full FITS header (stored as JSON for complete flexibility)
    header_json = Column(Text)  # Complete FITS header as JSON
    
    # SIMBAD objects (stored as JSON string for flexibility)
    simbad_objects = Column(Text)  # JSON string of SIMBAD objects
    
    # Source analysis fields
    analysis_status = Column(String, default='not_analyzed')  # 'not_analyzed', 'analyzed', 'failed'
    analysis_date = Column(DateTime)  # When the analysis was performed
    analysis_method = Column(String)  # e.g., 'photutils', 'sextractor', etc.
    hfr = Column(Float)  # Half-Flux Radius (populated after source analysis)
    sources_count = Column(Integer)  # Number of detected sources (populated after source analysis)
    
    # Run association
    run_id = Column(Integer, ForeignKey('runs.id'), nullable=True)
    
    # Relationships
    sources = relationship("Source", back_populates="fits_file", cascade="all, delete-orphan")
    run = relationship("Run", back_populates="fits_files")
    
    def __repr__(self):
        return f"<FitsFile(id={self.id}, path='{self.path}', target='{self.target}')>"

class Source(Base):
    """Model representing a detected source in a FITS file."""
    __tablename__ = 'sources'
    
    # Primary key
    id = Column(Integer, primary_key=True)
    
    # Foreign key to FitsFile
    fits_file_id = Column(Integer, ForeignKey('fits_files.id'), nullable=False)
    
    # Source coordinates (pixel coordinates)
    x = Column(Float, nullable=False)
    y = Column(Float, nullable=False)
    
    # World coordinates for cross-image matching
    ra = Column(Float)  # Right Ascension (deg)
    dec = Column(Float)  # Declination (deg)
    source_id = Column(String)  # Unique identifier for cross-image matching
    
    # Source properties
    fwhm = Column(Float)
    magnitude = Column(Float)
    flux = Column(Float)
    
    # Additional source metadata (stored as JSON for flexibility)
    source_metadata = Column(Text)  # JSON string for additional properties
    
    # Relationship
    fits_file = relationship("FitsFile", back_populates="sources")
    
    def __repr__(self):
        return f"<Source(id={self.id}, x={self.x}, y={self.y}, magnitude={self.magnitude})>" 

class CalibrationMaster(Base):
    """Model representing a calibration master FITS file (e.g., master dark, flat, bias)."""
    __tablename__ = 'calibration_masters'

    # Primary key
    id = Column(Integer, primary_key=True)

    # File information
    path = Column(String, unique=True, nullable=False)
    date = Column(String, nullable=False)  # Only the date part (YYYY-MM-DD)

    # Calibration frame type
    frame = Column(String, nullable=False)  # 'Dark', 'Flat', or 'Bias'

    # Image parameters
    filter_name = Column(String)  # Astronomical filter (L, R, G, B, Ha, O, S, V, etc.)
    exptime = Column(Float)
    gain = Column(Float)
    offset = Column(Float)
    focus_position = Column(Integer)  # From FOCUSPOS header
    ccd_temp = Column(Float)
    binning = Column(String)  # e.g., "1x1", "2x2"

    # Image dimensions
    size_x = Column(Integer)  # NAXIS1
    size_y = Column(Integer)  # NAXIS2

    # FITS header (stored as JSON)
    header_json = Column(Text)  # Complete FITS header as JSON

    # Number of images integrated to create this master file
    integration_count = Column(Integer)

    def __repr__(self):
        return f"<CalibrationMaster(id={self.id}, path='{self.path}', frame='{self.frame}', date='{self.date}')>"

class Run(Base):
    """Model representing a run - a set of shots of the same target taken around the same time."""
    __tablename__ = 'runs'
    
    # Primary key
    id = Column(Integer, primary_key=True)
    
    # Run information
    target = Column(String, nullable=False)
    start_time = Column(DateTime, nullable=False)  # Earliest file in the run
    end_time = Column(DateTime, nullable=False)    # Latest file in the run
    
    # User-defined comment
    comment = Column(Text, nullable=True)
    
    # Badges (comma-separated list, e.g., "mpc,other")
    badges = Column(Text, nullable=True)
    
    # Relationships
    # Note: cascade is NOT set to delete-orphan - we want to keep runs even if files are deleted
    # Run cleanup is handled by DatabaseManager methods
    fits_files = relationship("FitsFile", back_populates="run")
    
    def __repr__(self):
        return f"<Run(id={self.id}, target='{self.target}', start_time='{self.start_time}', end_time='{self.end_time}')>"

class FollowUpFilter(Base):
    """Per-target filter selections for follow-up / session stack generation."""
    __tablename__ = 'follow_up_filters'

    target_name = Column(String, primary_key=True)
    filter_name = Column(String, primary_key=True)

    def __repr__(self):
        return f"<FollowUpFilter(target={self.target_name!r}, filter={self.filter_name!r})>"


class ReferenceStack(Base):
    """Session stack chosen as the REF of region comparisons for a target and filter
    (without one, the oldest stack is used)."""
    __tablename__ = 'reference_stacks'

    target_name = Column(String, primary_key=True)
    filter_name = Column(String, primary_key=True)
    stack_path = Column(String, nullable=False)

    def __repr__(self):
        return (
            f"<ReferenceStack(target={self.target_name!r}, filter={self.filter_name!r}, "
            f"path={self.stack_path!r})>"
        )


class MPCLog(Base):
    """Model representing a Minor Planet Center observation log entry."""
    __tablename__ = 'mpc_log'
    
    # Primary key
    id = Column(Integer, primary_key=True)
    
    # Observation information
    observation_date = Column(DateTime, nullable=False)  # Start of observation
    target_name = Column(String, nullable=False)
    ra_center = Column(Float)  # Right Ascension of first image (degrees)
    dec_center = Column(Float)  # Declination of first image (degrees)
    
    # Observation parameters
    num_images = Column(Integer, nullable=False)
    single_exposure = Column(Float)  # Single image exposure time (seconds)
    total_exposure = Column(Float)  # Total exposure time (seconds)
    magnitude = Column(Float)  # Magnitude
    motion = Column(Float)  # Motion in arcseconds per minute ("/mn)
    status = Column(String, nullable=False)  # 'Found' or 'Not Found'
    
    # Comment from the run
    comment = Column(Text, nullable=True)
    
    def __repr__(self):
        return f"<MPCLog(id={self.id}, target='{self.target_name}', date='{self.observation_date}', status='{self.status}')>"


class RegionOfInterest(Base):
    """Sky region defined on a platesolved image (axis-aligned RA/Dec box)."""
    __tablename__ = 'regions_of_interest'
    __table_args__ = (UniqueConstraint('target', 'name', name='uq_region_target_name'),)

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    target = Column(String, nullable=False)
    ra_min = Column(Float, nullable=False)
    ra_max = Column(Float, nullable=False)
    dec_min = Column(Float, nullable=False)
    dec_max = Column(Float, nullable=False)
    defined_from_path = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False)

    views = relationship("RegionView", back_populates="region", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<RegionOfInterest(id={self.id}, name={self.name!r}, target={self.target!r})>"


class RegionView(Base):
    """Generated PNG crop of a region from a stack FITS file."""
    __tablename__ = 'region_views'

    id = Column(Integer, primary_key=True)
    region_id = Column(Integer, ForeignKey('regions_of_interest.id'), nullable=False)
    stack_fits_path = Column(String, nullable=False)
    png_path = Column(String, unique=True, nullable=False)
    date_obs = Column(DateTime, nullable=True)
    display_min = Column(Float, nullable=True)
    display_max = Column(Float, nullable=True)

    region = relationship("RegionOfInterest", back_populates="views")

    def __repr__(self):
        return f"<RegionView(id={self.id}, region_id={self.region_id}, png_path={self.png_path!r})>" 