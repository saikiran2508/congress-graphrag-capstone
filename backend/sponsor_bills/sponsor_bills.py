"""Sponsor-bills API for the iCitizen site (written by Aditi Reddy Doma).

Flask app with a Serverless Framework config (serverless.yml) for AWS Lambda.
``GET /bills/sponsor/<name>`` returns every bill a member of Congress sponsored, grouped by
policy area (``Subject``), read from iCitizen's DynamoDB ``Bills`` table. Run locally with
``python sponsor_bills.py`` (port 5002); needs AWS credentials with read access to that table.
"""
import json
import boto3
from flask import Flask, request, jsonify
from flask_cors import CORS
from decimal import Decimal

app = Flask(__name__)
CORS(app)

# DynamoDB setup
dynamodb = boto3.resource('dynamodb', region_name='us-east-2')
bills_table = dynamodb.Table('Bills')

class DecimalEncoder(json.JSONEncoder):
    """Handle DynamoDB Decimal type in JSON responses"""
    def default(self, o):
        """Convert DynamoDB Decimal values to strings; defer everything else to the base encoder."""
        if isinstance(o, Decimal):
            return str(o)
        return super().default(o)


@app.route('/bills/sponsor/<sponsor_name>', methods=['GET'])
def get_bills_by_sponsor(sponsor_name):
    """
    GET /bills/sponsor/{sponsor_name}
    Returns all bills sponsored by a representative, grouped by Subject
    
    Example: GET /bills/sponsor/John%20Thune
    
    Response:
    {
        "sponsor": "John Thune",
        "billCount": 5,
        "billsBySubject": {
            "International Affairs": [bill1, bill2],
            "Finance and Financial Sector": [bill3, bill4, bill5]
        }
    }
    """
    try:
        response = bills_table.scan(
            FilterExpression='Sponsor.#name = :name',
            ExpressionAttributeNames={'#name': 'name'},
            ExpressionAttributeValues={':name': sponsor_name}
        )
        
        bills = response.get('Items', [])
        
        # Group by Subject domain
        bills_by_subject = {}
        for bill in bills:
            subject = bill.get('Subject', 'Other')
            if subject not in bills_by_subject:
                bills_by_subject[subject] = []
            bills_by_subject[subject].append(bill)
        
        return jsonify({
            'sponsor': sponsor_name,
            'billCount': len(bills),
            'billsBySubject': bills_by_subject
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({'status': 'healthy'}), 200


if __name__ == '__main__':
    app.run(debug=True, port=5002)
